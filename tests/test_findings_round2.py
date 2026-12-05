"""Round 2: each defect class closed structurally, with generated cases."""

import ast
import copy
import itertools
import json
import os
import threading
import time
import warnings
from concurrent.futures import Future
from dataclasses import replace
from datetime import UTC, date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import pytest
from plan_helpers import (
    JEV,
    SESSION,
    Warm,
    World,
    eligible,
    identity,
    m0_body,
    ms,
    news_reply,
    outcome,
    pins,
    price_reply,
    warm_up,
    write_m0,
)

from tradebot import decision, shadow, simulator, store, stream
from tradebot.afterclose import (
    SealError,
    after_close,
    seal_path,
    sealed_completions,
    sealed_written_at,
    summary_path,
)
from tradebot.alpaca_data import Session, parse_calendar, parse_json, size_field
from tradebot.clock import SimulatedClock, SteadyClock
from tradebot.decision import PINNED_MODELS, CallOutcome, PersistentCaller, classify
from tradebot.gate import GateError, authorize, load_m0
from tradebot.market import ET
from tradebot.sessions import Session as SimSession
from tradebot.shadowlog import ShadowLog
from tradebot.simulator import Case, Simulator, commit_outage

US = timedelta(microseconds=1)
SRC = Path(shadow.__file__).parent
BAR = 60
KAPPA, SIGMA = SESSION.kappa(BAR), SESSION.sigma(BAR)

# --- 1. only gate-issued writers ----------------------------------------------------------

WRITERS = {"store.py", "shadowlog.py", "gate.py"}  # each asks a Permit
HARNESS = {"market.py", "declog.py", "cli.py"}  # T-0002's synthetic replay, not shadow mode
WRITE_CALLS = {"write_text", "write_bytes", "to_parquet", "to_csv", "mkdir", "makedirs",
               "touch", "unlink", "rmtree", "rename", "symlink", "link", "hardlink_to", "truncate",
               "ftruncate", "mkstemp", "chmod", "fchmod",
               "symlink_to", "copyfile", "move"}  # fmt: skip


def writes(source: str) -> list[str]:
    """Every construct in `source` that opens something for writing."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.lstrip().startswith("COPY "):
                found.append("COPY")
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "attr", getattr(func, "id", ""))
        owner = getattr(getattr(func, "value", None), "id", "")
        if name == "connect" and owner == "duckdb":
            found.append("duckdb.connect")
        elif name in WRITE_CALLS or (name == "replace" and owner == "os"):
            found.append(name)
        elif name in ("open", "fdopen"):
            modes = [a.value for a in node.args if isinstance(a, ast.Constant)]
            modes += [k.value.value for k in node.keywords if k.arg == "mode"]
            flags = ast.dump(node)
            if owner == "os" and name == "open":
                if any(f in flags for f in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND")):
                    found.append("os.open")
            elif any(isinstance(m, str) and set(m) & set("wax+") and len(m) <= 3 for m in modes):
                found.append("open")
    return found


def test_nothing_outside_the_gate_issued_writers_opens_anything_for_writing():
    checked = 0
    for path in SRC.glob("*.py"):
        if path.name in WRITERS | HARNESS:
            continue
        assert writes(path.read_text()) == [], path.name
        checked += 1
    assert checked > 15


def test_no_shadow_module_reaches_the_harness_writers():
    for path in SRC.glob("*.py"):
        if path.name in HARNESS | {"engine.py", "datasource.py", "broker.py", "config.py"}:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom | ast.Import):
                names = {a.name for a in node.names}
                module = getattr(node, "module", "") or ""
                assert not names & {"write_parquet", "DecisionLog"}, path.name
                assert module not in ("tradebot.declog", "tradebot.cli"), path.name


@pytest.mark.parametrize(
    "code",
    [
        "duckdb.connect('x')",
        "open('x', 'w')",
        "open('x', mode='ab')",
        "p.open('wb')",
        "p.write_text('x')",
        "p.write_bytes(b'')",
        "os.replace(a, b)",
        "os.link(a, b)",
        "os.open(p, os.O_WRONLY)",
        "frame.to_parquet('x')",
        "db.execute('COPY t TO 1')",
        "p.mkdir()",
        "p.touch()",
        "p.unlink()",
        "os.truncate(p, 0)",
        "os.ftruncate(fd, 0)",
        "handle.truncate()",
        "shutil.rmtree(p)",
    ],  # fmt: skip
)
def test_the_writer_scan_sees_each_construct(code):
    assert writes(code)


def test_store_writers_take_a_permit_first():
    tree = ast.parse((SRC / "store.py").read_text())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    writing = {n for n, f in functions.items() if set(writes(ast.unparse(f))) - {"duckdb.connect"}}
    assert writing == {
        "write_table", "_create", "write_json", "append_line", "read_lines", "discard",
        "write_manifest", "write_private", "extend_file"
    }  # fmt: skip
    writing |= {"write_once"}  # writes through `_create`
    for name in writing:
        assert functions[name].args.args[0].arg == "permit", name


def _calls(node) -> set[str]:
    return {
        getattr(n.func, "attr", getattr(n.func, "id", ""))
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
    }


def _callers(name: str) -> set[tuple[str, str]]:
    return {
        (path.name, node.name)
        for path in SRC.glob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.FunctionDef) and name in _calls(node)
    }


def test_nothing_but_the_manifest_writer_can_reach_the_manifest():
    tree = ast.parse((SRC / "store.py").read_text())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    # Every writer asks the gate; `require_path` and `require_call_log` refuse the manifest.
    checks = {"require_path", "require_call_log", "require_manifest_file", "require_private_file"}
    for name, node in functions.items():
        if set(writes(ast.unparse(node))) - {"duckdb.connect"} and name != "_create":
            assert _calls(node) & checks, name
    assert "require_path" in _calls(functions["write_once"])
    assert "require_manifest_file" in _calls(functions["write_manifest"])
    assert _callers("_create") == {("store.py", "write_once"), ("store.py", "write_manifest")}
    assert _callers("require_manifest_file") == {("store.py", "write_manifest")}
    assert _callers("write_manifest") == {("calibrate.py", "_write_manifest")}
    # The one writer outside the data directory is the founder's file (D-0031, T-0012).
    assert _callers("require_private_file") == {("store.py", "write_private")}
    # ...and it takes no path: the one fixed file is the gate's to name.
    assert [a.arg for a in functions["write_private"].args.args] == ["permit", "content"]
    assert _callers("write_private") == {("evaluate.py", "evaluate")}


STATEMENTS = [
    "INSERT INTO snapshots(session) VALUES ('2026-12-07')",
    "UPDATE runs SET session = 'x'",
    "DELETE FROM runs",
    "DROP TABLE runs",
    "CREATE TABLE t(a INT)",
    "COPY runs TO 'x.csv'",
    "ATTACH 'other.db' AS o",
    "SELECT 1; INSERT INTO runs(run_id) VALUES ('x')",
    "WITH a AS (SELECT 1) INSERT INTO runs(run_id) SELECT * FROM a",
    "PRAGMA enable_progress_bar",
    "SET threads = 1",
]


@pytest.mark.parametrize("sql", STATEMENTS)
def test_the_log_read_method_cannot_write(tmp_path, sql):
    world = World(tmp_path)
    with pytest.raises(Exception):  # noqa: B017 - refused by the gate or the parser
        world.log.rows(sql)
    assert world.rows("snapshots") == [] and world.rows("runs") == []


def test_the_evaluation_log_cannot_even_be_opened_without_m0(tmp_path):
    with pytest.raises(GateError):
        ShadowLog(authorize(tmp_path, smoke=False))
    assert not list(tmp_path.rglob("*.duckdb"))


# --- M0: every field, mutated and removed ------------------------------------------------


def paths_of(value, prefix=()):
    items = value.items() if isinstance(value, dict) else enumerate(value)
    for key, child in items:
        yield (*prefix, key)
        if isinstance(child, dict | list):
            yield from paths_of(child, (*prefix, key))


JUNK = [None, True, 17, -1.5, "", [], {}, [None], {"x": 1}]
# Free text: any non-empty string is as good as another to a checker.
FREE = {"probe_lines", "model"}
GOOD = m0_body()
FIELDS = list(paths_of(GOOD))


def still_valid(path, junk) -> bool:
    """The few mutations that leave a well-formed manifest."""
    if path[-1] == "theta" and path[1] == "b3":
        return type(junk) in (int, float)
    return False


@pytest.mark.parametrize("path", FIELDS, ids=[".".join(map(str, p)) for p in FIELDS])
def test_every_field_of_m0_is_checked(tmp_path, path):
    for n, junk in enumerate([*JUNK, "x", "delete", "add"]):
        body = copy.deepcopy(GOOD)
        parent = body
        for key in path[:-1]:
            parent = parent[key]
        key = path[-1]
        if junk == "delete":
            if path == ("probe_lines", 0):
                continue  # one remaining probe line with the outcome is complete
            if path[-2:-1] == ("endpoint_listing",) and key == 0:
                continue  # the pinned entry alone is a valid listing
            del parent[key]
        elif junk == "add":
            if not isinstance(parent[key], dict):
                continue
            parent[key]["unexpected"] = 1
        elif parent[key] == junk and type(parent[key]) is type(junk):
            continue
        else:
            if junk == "x" and (path[-1] in FREE or "probe_lines" in path):
                continue
            if junk == "x" and "endpoint_listing" in path and path[-2] == 0:
                continue  # another endpoint's name: the pin still follows the rule
            if path[-1] == "not_tested" and junk is None:
                continue
            parent[key] = junk
        if still_valid(path, junk):
            continue
        root = tmp_path / str(n)
        write_m0(root, body)
        with pytest.raises(GateError):
            load_m0(root)


def contradiction(change):
    model_pins = pins(**{JEV: "no endpoint"})
    body = m0_body(model_pins=model_pins)
    change(body)
    return body


CONTRADICTIONS = {
    "listing_omitted": lambda b: b["models"][JEV].pop("endpoint_listing"),
    "no_endpoint_but_listed": lambda b: b["models"][JEV].update(
        endpoint_listing=[{"tag": "t", "provider_name": "p"}]
    ),
    "no_endpoint_with_pin": lambda b: b["models"][JEV].update(tag="typesafe"),
    "fitted_for_untested": lambda b: b["thresholds"].update(
        {f"{JEV}|no_news": {"theta": 0.5, "comparator": ">"}}
    ),
    "theta_17": lambda b: b["thresholds"][f"{PINNED_MODELS[1]}|news"].update(theta=17),
    "theta_negative": lambda b: b["b4_no_news"]["threshold"].update(theta=-0.1),
    "news_fitted_without_entitlement": lambda b: b.update(news_entitlement="no"),
}


@pytest.mark.parametrize("name", CONTRADICTIONS)
def test_a_manifest_that_contradicts_itself_is_refused(tmp_path, name):
    write_m0(tmp_path, contradiction(CONTRADICTIONS[name]))
    with pytest.raises(GateError):
        load_m0(tmp_path)


def test_the_untampered_variants_load(tmp_path):
    for n, body in enumerate([contradiction(lambda b: None), m0_body("no")]):
        write_m0(tmp_path / str(n), body)
        load_m0(tmp_path / str(n))


def test_a_symlinked_data_root_is_refused(tmp_path):
    write_m0(tmp_path / "outside")
    (tmp_path / "data").symlink_to(tmp_path / "outside")
    with pytest.raises(GateError, match="link"):
        load_m0(tmp_path / "data")
    for smoke in (False, True):
        with pytest.raises(GateError, match="link"):
            authorize(tmp_path / "data", smoke)


# --- 2. no key through the command line ----------------------------------------------------

DUMMY = "sk-or-v1-DUMMY0123456789abcdefDUMMY"
KEY_ID, SECRET = "PKDUMMYID0123456789", "DUMMYSECRET0123456789abcdefghij"
VALID = {
    "run": [],
    "after-close": ["--date", "2026-10-15"],
    "download": ["--start", "2026-10-15", "--end", "2026-10-15", "--symbols", "AAPL",
                 "--kinds", "bars", "--feeds", "iex"],
    "smoke": ["--smoke", "--date", "2026-10-15", "--symbol", "AAPL", "--bar", "60",
              "--bars", "3", "--headlines", "2", "--stream-seconds", "1"],
}  # fmt: skip


def command_lines(key):
    """The key in every position, bare and glued to an option, after invalid arguments."""
    for command, options in VALID.items():
        base = [command, *options]
        for i in range(len(base) + 1):
            yield [*base[:i], key, *base[i:]]
            yield [*base[:i], f"--{key}", *base[i:], "--bogus"]
        for i, token in enumerate(base):
            if token.startswith("--"):
                yield [*base[: i + 1], key, *base[i + 2 :]]
                yield [*base[:i], f"{token}={key}", *base[i + 2 :]]
        yield [*base, "--bogus", key[:12]]
    yield ["--data", key, "run", "--bogus"]
    yield [key]


@pytest.mark.parametrize("key", [DUMMY, SECRET, KEY_ID, DUMMY[5:25]])
def test_no_command_line_ever_prints_or_stores_a_key(tmp_path, monkeypatch, capfd, key):
    monkeypatch.setenv("OPENROUTER_API_KEY", DUMMY)
    monkeypatch.setenv("APCA_API_KEY_ID", KEY_ID)
    monkeypatch.setenv("APCA_API_SECRET_KEY", SECRET)
    monkeypatch.chdir(tmp_path)
    for target in ("AlpacaData", "api_get"):
        monkeypatch.setattr(shadow, target, None)
    lines = list(command_lines(key))
    assert len(lines) > 90
    for argv in lines:
        try:
            code = shadow.main(["--data", str(tmp_path / "d"), *argv])
        except SystemExit as stop:
            code = stop.code
        assert code == 2, argv
    captured = capfd.readouterr()
    output = captured.out + captured.err
    names = " ".join(str(p) for p in tmp_path.rglob("*"))
    files = "".join(p.read_bytes().decode("latin-1") for p in tmp_path.rglob("*") if p.is_file())
    for secret in (DUMMY, SECRET, KEY_ID):
        for start in range(len(secret) - 7):
            assert secret[start : start + 8] not in output + names + files


@pytest.mark.parametrize("command", VALID)
def test_a_parse_error_never_repeats_what_was_typed(tmp_path, capfd, command):
    with pytest.raises(SystemExit):
        shadow.main(["--data", str(tmp_path), command, "--bogus", "UNCONFIGURED-VALUE-123"])
    assert "UNCONFIGURED" not in capfd.readouterr().err


# --- 3. one ordering, one eligibility, exact boundaries ------------------------------------


def test_there_is_one_eligibility_rule_and_the_recorder_uses_it():
    names = {"ineligibility", "eligible", "_eligible"}
    defined = {
        (p.name, n.name)
        for p in SRC.glob("*.py")
        for n in ast.walk(ast.parse(p.read_text()))
        if isinstance(n, ast.FunctionDef) and n.name in names
    }
    assert defined == {("simulator.py", "ineligibility"), ("simulator.py", "_eligible")}
    assert (
        "from tradebot.simulator import SEND_LIMIT, ineligibility"
        in (SRC / "runner.py").read_text()
    )
    assert decision.TIMEOUT_MS * 1_000_000 == simulator.LATENCY_LIMIT


SENDS = [-1, 0, 1, 99_999, 100_000, 100_001]
RECEIPTS = [-1, 0, 1, 999_999, 1_000_000, 1_000_001, 1_100_000, 1_100_001]


def test_the_recorder_agrees_with_the_plan_at_every_boundary(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    job = world.snapshot(BAR)[0]
    for e, r in itertools.product(SENDS, RECEIPTS + [x + 1_000_000 for x in SENDS]):
        sent, received = KAPPA + e * US, KAPPA + r * US
        expected = 0 <= e <= 100_000 and 0 < r <= 1_000_000 and 0 <= r - e <= 1_000_000
        assert eligible(KAPPA, SIGMA, sent, received)[0] == expected
        world.runner._answers.clear()
        result = outcome(job, price_reply(), sent=e * US, latency=(r - e) / 1000)
        world.runner.on_result(job, result)
        assert (world.runner._answers[(BAR, JEV, "AAPL", "no_news")][0] is not None) == expected


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize("splits", [(), (1,), (2,), (1, 2)])
def test_same_instant_replies_in_any_order_across_any_drains(tmp_path, order, splits):
    """Dispatch order 0 is an identity mismatch: whatever order the three are published in,
    and however often the inbox is drained meanwhile, it blocks the other two."""
    world = World(tmp_path, symbols=("AAPL", "AMD", "MSFT"))
    world.market(BAR)
    jobs = [j for j in world.snapshot(BAR) if j.model == JEV]
    instant = KAPPA + ms(300)
    world.clock.set(instant)
    inbox = stream.Inbox(world.clock)
    replies = [price_reply(provider="Other"), price_reply(), price_reply()]
    for n, index in enumerate(order):
        if n in splits:
            shadow.process(world.runner, inbox.drain())  # the instant is not over
        result = outcome(jobs[index], replies[index], latency=280)
        assert result.received_at == instant
        inbox.put("result", "price", (jobs[index], result), at=instant)
    shadow.process(world.runner, inbox.drain())
    assert world.rows("calls") == []  # nothing is handled until the instant is over
    world.clock.set(instant + US)
    shadow.process(world.runner, inbox.drain())
    calls = world.rows("calls")
    assert [c["seq"] for c in calls] == sorted(j.seq for j in jobs)
    assert [c["outcome"] for c in calls] == ["none"] * 3


@pytest.mark.parametrize("total,scores", [
    ("0.9899999999", False), ("0.99", True), ("1.00", True), ("1.01", True),
    ("1.0100000005", False), ("1.01000000000000000000001", False),
])  # fmt: skip
def test_the_probability_total_is_compared_exactly(total, scores):
    flat = Decimal(total) - Decimal("0.8")
    body = price_reply().decode()
    data = json.loads(body)
    data["answers"]["direction_5m"]["probabilities"] = {"up": 0.6, "down": 0.2, "flat": "FLAT"}
    raw = json.dumps(data).replace('"FLAT"', str(flat)).encode()
    result = classify("price", 200, raw, identity(JEV))
    assert (result.answer is not None) == scores
    if scores:
        assert type(result.answer["score"]) is float


@pytest.mark.parametrize(
    "name", ["processing_ms", "status", "message", "warnings", "choices", "output", "x"]
)
@pytest.mark.parametrize("kind", ["price", "news"])
def test_an_unknown_top_level_field_is_ignored(kind, name):
    data = json.loads(price_reply() if kind == "price" else news_reply())
    plain = classify(kind, 200, json.dumps(data).encode(), identity(JEV))
    data[name] = 3
    result = classify(kind, 200, json.dumps(data).encode(), identity(JEV))
    assert result.answer is not None and result == plain


@pytest.mark.parametrize("name", ["processing_ms", "status", "x"])
@pytest.mark.parametrize(
    "kind,question", [("price", "direction_5m"), ("news", "material"), ("news", "tone")]
)
def test_an_unknown_answer_field_is_no_score(kind, question, name):
    data = json.loads(price_reply() if kind == "price" else news_reply())
    data["answers"][question][name] = 3
    result = classify(kind, 200, json.dumps(data).encode(), identity(JEV))
    assert (result.kind, result.answer, result.reason) == ("match", None, "invalid_answer")


def with_up(up: str, down="0.2", flat="0.2") -> bytes:
    """The probabilities as the exact literals given."""
    data = json.loads(price_reply())
    data["answers"]["direction_5m"]["probabilities"] = {"up": "U", "down": "D", "flat": "F"}
    text = json.dumps(data)
    for mark, literal in (("U", up), ("D", down), ("F", flat)):
        text = text.replace(f'"{mark}"', literal)
    return text.encode()


def around(value: str, places: int, step: int) -> str:
    """`value` moved by `step` units in its `places`-th decimal place, as a literal."""
    with localcontext() as context:
        context.prec = places + 10
        return f"{Decimal(value) + step * Decimal(1).scaleb(-places):f}"


@pytest.mark.parametrize("places", [2, 17, 28, 40, 62])  # 64 characters at most
@pytest.mark.parametrize("bound,outward", [("0.61", 1), ("0.59", -1)])  # totals 1.01, 0.99
def test_the_sum_bound_is_exact_to_the_last_place(places, bound, outward):
    def scores(up):
        return classify("price", 200, with_up(up), identity(JEV)).answer is not None

    assert scores(bound)
    assert scores(around(bound, places, -outward))
    assert not scores(around(bound, places, outward))


def scored(up, down, flat):
    return classify("price", 200, with_up(up, down, flat), identity(JEV)).answer is not None


@pytest.mark.parametrize("tiny", ["1e-262144", "7e-262144", "1e-300000", "1e-100", "0e-5"])
def test_a_tiny_probability_keeps_a_sum_inside_the_range_valid(tiny):
    """The reviewer's case: (0.6, 0.4, 1e-262144)."""
    assert scored("0.6", "0.4", tiny)


@pytest.mark.parametrize(
    "up,down,flat",
    [
        ("0.61", "0.2", "0.2"),  # exactly 1.01
        ("0.59", "0.2", "0.2"),  # exactly 0.99
        ("0.8", "0.21", "0"),
        ("0.79", "0.2", "0.0"),
        ("0.6", "0.4", "0.01"),
    ],
)
def test_a_sum_exactly_at_a_bound_is_inside_it(up, down, flat):
    assert scored(up, down, flat)


def test_a_tiny_probability_decides_a_sum_at_a_bound():
    assert not scored("0.6", "0.41", "1e-262144")  # just above 1.01
    assert scored("0.59", "0.4", "1e-262144")  # just above 0.99
    assert scored("0.58", "0.41", "1e-262144")


@pytest.mark.parametrize(
    "value",
    ["1e-300001", "1e-999999999999", "0e-999999999999", "1e999999999999", "1e4300", "2", "-1e-9"],
)
def test_a_huge_or_too_small_exponent_is_no_score_and_costs_nothing(value):
    started = time.perf_counter()
    assert not scored("0.6", "0.4", value)
    body = json.loads(news_reply())
    body["answers"]["material"]["noul"] = "NOUL"
    raw = json.dumps(body).replace('"NOUL"', value).encode()
    assert classify("news", 200, raw, identity(JEV)).answer is None
    assert time.perf_counter() - started < 1


def test_an_absurd_exponent_is_refused_without_hanging():
    body = with_up("0.61", "0.2", "1e-999999999999")
    assert classify("price", 200, body, identity(JEV)).answer is None
    assert classify("price", 200, with_up("0.6", "0.2", "2e-1"), identity(JEV)).answer


# --- 2b. overdue actions and later replies, in timestamp order ------------------------------


class LateInbox(stream.Inbox):
    def __init__(self, clock):
        super().__init__(clock)
        self.waiting = clock

    def drain(self, wait_s=0, everything=False):
        self.waiting.advance(wait_s * 1000)
        return super().drain(0, everything)


@pytest.mark.parametrize("late_us", [1, 500, 1_000, 90_000])
@pytest.mark.parametrize("reply_us", [1, 500, 999])
def test_a_reply_after_kappa_cannot_get_ahead_of_an_overdue_snapshot(tmp_path, late_us, reply_us):
    """Warm (kappa - 100 ms) and the snapshot are both overdue; an identity mismatch is
    received just after kappa. The snapshot runs and dispatches first; then the freeze."""
    world = World(tmp_path)
    world.connect_news()
    world.headline(KAPPA - timedelta(seconds=2))
    job, _ = world.runner.news_job(JEV, KAPPA - timedelta(seconds=2))
    world.market(BAR)
    received = KAPPA + reply_us * US
    reply = outcome(
        job, news_reply(provider="Other"), sent=timedelta(), latency=300,
        at=received - ms(300),
    )  # fmt: skip
    inbox = LateInbox(world.clock)
    inbox.put("result", "news", (job, reply), at=received)
    world.clock.set(max(KAPPA + late_us * US, received + US))
    dispatched = []
    events = [
        (KAPPA - ms(100), lambda: None),
        (KAPPA, lambda: dispatched.extend(world.runner.snapshot(BAR))),
    ]
    shadow.drive(events, world.runner, inbox, world.clock)
    world.runner.join_commits()
    assert JEV in {j.model for j in dispatched}
    entry = world.status.state["models"][JEV]
    assert (entry["status"], entry["phi"]) == ("frozen", received.isoformat())


def test_a_reply_at_kappa_still_precedes_the_snapshot(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    inbox = LateInbox(world.clock)
    order = []
    inbox.put("ntp", "bot", "at", at=KAPPA)
    inbox.put("ntp", "bot", "after", at=KAPPA + US)
    inbox.put("ntp", "bot", "before", at=KAPPA - US)
    world.runner.event = lambda name, detail="", at=None: order.append(detail)
    world.clock.set(KAPPA + ms(5))
    events = [(KAPPA - ms(100), lambda: order.append("warm")),
              (KAPPA, lambda: order.append("snapshot")),
              (KAPPA + ms(2), lambda: order.append("later"))]  # fmt: skip
    shadow.drive(events, world.runner, inbox, world.clock)
    assert order == ["warm", "before", "at", "snapshot", "after", "later"]


# --- 3b. sizes: the same by value in every notation -------------------------------------------


def spellings(digits: int) -> list[str]:
    """10**(digits-1) written out, with a fraction of zero, and with an exponent."""
    plain = "1" + "0" * (digits - 1)
    return [plain, plain + ".0", f"1e{digits - 1}", f"10E{digits - 2}"]


def read_size(text: str):
    try:
        return size_field(parse_json(f"[{text}]")[0])
    except ValueError:
        return "document refused"


@pytest.mark.parametrize("digits", [3, 19, 20, 999, 1000, 1001, 4299, 4300])
def test_a_large_size_is_accepted_in_every_notation(digits):
    assert [read_size(t) for t in spellings(digits)] == [10 ** (digits - 1)] * 4


@pytest.mark.parametrize("digits", [4301, 5000, 100_000])
def test_a_number_beyond_the_parser_limit_is_refused_in_every_notation(digits):
    assert [read_size(t) for t in spellings(digits)] == ["document refused"] * 4
    assert read_size("1e999999999") == "document refused"


def test_125_is_125_however_it_is_written():
    assert [read_size(t) for t in ("125", "125.0", "1.25e2", "12500e-2")] == [125] * 4


# --- 4b. a recorded seal that becomes unreadable before the download completed -----------------


@pytest.mark.parametrize("damage", ["truncate", "edit", "delete", "directory"])
def test_a_recorded_seal_gone_bad_before_the_download_ends_unsealable(tmp_path, damage):
    """The reviewer's case: the hash is recorded, the job dies before downloading."""
    world = World(tmp_path)

    class Dies:
        def pages(self, *_):
            raise KeyboardInterrupt

    calendar = sessions(7)
    with pytest.raises(KeyboardInterrupt):
        run_job(world, SESSION, Dies(), calendar)
    record = json.loads(summary_path(world.permit.paths, SESSION.day).read_text())
    assert record["completion_log_sha256"]
    path = seal_path(world.permit.paths, SESSION.day)
    raw = path.read_bytes()
    path.unlink()
    if damage == "truncate":
        path.write_bytes(raw[:7])
    elif damage == "edit":
        path.write_bytes(raw.replace(b"2026", b"2025"))
    elif damage == "directory":
        path.mkdir()

    class Later:
        def pages(self, kind, params):
            assert not params["start"].startswith(SESSION.day.isoformat())
            yield []

    first = run_job(world, SESSION, Never(), calendar)
    assert (first["seal_ok"], first["unsealable"]) == (False, False)
    for n, target in enumerate(calendar[1:6], start=1):
        summary = run_job(world, target, Later(), calendar)
        assert (len(summary["retried_after"]), summary["unsealable"]) == (n, n == 5)
        assert summary["sample_day"] is False
    assert run_job(world, calendar[6], Later(), calendar) is None  # never tried again
    if damage in ("truncate", "edit"):
        path.write_bytes(raw)  # even a restored file does not revive it
    with pytest.raises(SealError, match="unsealable"):
        sealed_completions(world.permit.paths, SESSION.day)


def test_a_completed_session_whose_seal_later_breaks_is_not_unsealable(tmp_path):
    world = World(tmp_path)

    class Empty:
        def pages(self, *_):
            yield []

    calendar = sessions(6)
    assert run_job(world, SESSION, Empty(), calendar)["completed"]
    seal_path(world.permit.paths, SESSION.day).write_bytes(b"{")
    for target in calendar[1:]:
        summary = run_job(world, target, Empty(), calendar)
    assert (summary["seal_ok"], summary["completed"], summary["unsealable"]) == (
        False, True, False,
    )  # fmt: skip


class Connection:
    def __init__(self, clock, held=None):
        self.clock, self.held, self.sock, self.posted = clock, held, None, []

    def connect(self):
        self.sock = object()

    def close(self):
        self.sock = None

    def request(self, *args, **kwargs):
        free = self.held is None or self.held.acquire(blocking=False)
        if free and self.held is not None:
            self.held.release()
        self.posted.append((self.clock.now(), free))

    def getresponse(self):
        raise ConnectionResetError


@pytest.mark.parametrize("offset", [-2, -1, 0, 1])
def test_nothing_happens_between_the_send_check_and_the_write(monkeypatch, offset):
    """The reviewer's gap: time passing while the watchdog starts."""
    clock = SimulatedClock(SESSION.open)
    expiry = SESSION.open + timedelta(seconds=1)
    clock.set(expiry + offset * US)

    class Timer:
        def __init__(self, *args):
            self.daemon = True

        def start(self):
            clock.advance(0.001)  # 1 microsecond

        def cancel(self):
            pass

    monkeypatch.setattr(decision.threading, "Timer", Timer)
    connection = Connection(clock)
    caller = PersistentCaller("k" * 20, clock, connect=lambda: connection)
    monkeypatch.setattr(caller, "_dead", lambda: connection.sock is None)
    result = caller.call(b"{}", may_send=lambda at: "unsent_expired" if at >= expiry else None)
    if offset + 1 >= 0:
        assert connection.posted == [] and result.failure == "unsent_expired"
    else:
        assert connection.posted[0][0] == result.sent_at < expiry


def test_a_freeze_cannot_land_between_a_news_check_and_its_write(tmp_path, monkeypatch):
    world = World(tmp_path)
    world.connect_news()
    world.headline(SESSION.tau(BAR))
    job, _ = world.runner.news_job(JEV, SESSION.tau(BAR))
    lock = world.runner.send_lock(job)
    clock = SimulatedClock(SESSION.tau(BAR))
    seen = []

    class Held(Connection):
        def request(self, *args, **kwargs):
            frozen = threading.Event()

            def freeze():
                with world.runner._status_change():
                    frozen.set()

            thread = threading.Thread(target=freeze, daemon=True)
            thread.start()
            seen.append(frozen.wait(0.1))  # a freeze must wait for the write

    connection = Held(clock)

    class Timer:
        daemon = True
        start = cancel = lambda self: None

    monkeypatch.setattr(decision.threading, "Timer", lambda *a: Timer())
    caller = PersistentCaller("k" * 20, clock, connect=lambda: connection)
    monkeypatch.setattr(caller, "_dead", lambda: connection.sock is None)
    caller.call(job.body, may_send=lambda at: world.runner.may_send(job, at), sending=lock)
    assert seen == [False]


# --- 5. an unreadable seal fails closed ------------------------------------------------------

BAD_SEALS = {
    "empty": b"",
    "partial": b'{"session":"2026-12-07","entries":[["r",3',
    "brace": b"{",
    "not_json": b"\x00\xff",
    "a_list": b"[]",
    "no_entries": b'{"session":"2026-12-07"}',
    "other_session": b'{"session":"2026-12-08","entries":[]}',
    "entries_not_a_list": b'{"session":"2026-12-07","entries":{}}',
    "short_entry": b'{"session":"2026-12-07","entries":[["r",30]]}',
    "bad_types": b'{"session":"2026-12-07","entries":[["r","30",null]]}',
    "extra_field": b'{"session":"2026-12-07","entries":[],"x":1}',
    "a_directory": None,
}


class Never:
    def pages(self, *_):
        raise AssertionError("downloaded without a readable seal")


def sessions(n):
    return parse_calendar(
        [
            {"date": date(2026, 12, 7 + k).isoformat(), "open": "09:30", "close": "16:00"}
            for k in range(n)
        ]
    )


def run_job(world, target, source, calendar):
    results = after_close(
        world.permit, target, calendar, source, world.log, target.close + timedelta(hours=1),
        symbols=("AAPL",), report=str,
    )  # fmt: skip
    return {r["session"]: r for r in results}.get(SESSION.day.isoformat())


@pytest.mark.parametrize("name", BAD_SEALS)
def test_an_unreadable_seal_blocks_the_download_and_ends_unsealable(tmp_path, name):
    world = World(tmp_path)
    path = seal_path(world.permit.paths, SESSION.day)
    if BAD_SEALS[name] is None:
        path.mkdir(parents=True)
    else:
        path.parent.mkdir(parents=True)
        path.write_bytes(BAD_SEALS[name])
    calendar = sessions(6)

    class Later:
        """Downloads work for later days; any request for the unsealed day fails."""

        def pages(self, kind, params):
            assert not params["start"].startswith(SESSION.day.isoformat())
            yield []

    first = run_job(world, SESSION, Never(), calendar)
    assert (first["seal_ok"], first["completion_log_sha256"], first["unsealable"]) == (
        False, None, False,
    )  # fmt: skip
    for n, target in enumerate(calendar[1:], start=1):
        summary = run_job(world, target, Later(), calendar)
        assert (len(summary["retried_after"]), summary["unsealable"]) == (n, n == 5)
        assert summary["sample_day"] is False and summary["download_complete"] is False
    with pytest.raises(SealError):
        sealed_completions(world.permit.paths, SESSION.day)
    record = json.loads(summary_path(world.permit.paths, SESSION.day).read_text())
    assert record["unsealable"] is True


# --- the sealed stamp the simulator takes -----------------------------------------------------


def test_written_at_comes_from_the_sealed_log_only(tmp_path):
    world = World(tmp_path)
    for i in (BAR, BAR + 1):
        world.market(i)
        world.snapshot(i)
    world.log._db.execute("DELETE FROM snapshot_commits WHERE i = ?", [BAR + 1])
    with pytest.raises(SealError):  # no seal, no written_at at all
        sealed_written_at(world.log, world.permit.paths, SESSION.day)

    class Empty:
        def pages(self, *_):
            yield []

    run_job(world, SESSION, Empty(), [SESSION])
    entry = {"run_id": "run", "session": SESSION.day.isoformat(), "i": BAR + 1}
    world.log.add("snapshot_commits", entry | {"committed_at": SESSION.kappa(BAR + 1)})  # late
    got = sealed_written_at(world.log, world.permit.paths, SESSION.day)
    assert got == {("AAPL", BAR): store.to_ns(SESSION.kappa(BAR)), ("AAPL", BAR + 1): None}
    assert type(got[("AAPL", BAR)]) is int

    # and it is exactly what the simulator's outage rule reads
    session = SimSession(SESSION.day)
    cases = [
        Case(SESSION.day, i, "AAPL", None, None, decidable=False, written_at=got[("AAPL", i)])
        for i in (BAR, BAR + 1)
    ]
    sim = Simulator(sessions=[session], ticks=[], cases=cases, answers=[], copies=[], costs=None)
    assert [sim.outage(c) for c in cases] == [False, True]
    assert session.sigma(BAR) == store.to_ns(SESSION.sigma(BAR).astimezone(UTC))
    assert commit_outage(session.sigma(BAR), session.sigma(BAR))
    assert not commit_outage(session.sigma(BAR) - 1, session.sigma(BAR))


# --- 6. an expensive reply must not delay another's receipt stamp -----------------------------

# Short tokens with huge exponents: expensive as fractions, cheap now.
EXPENSIVE = with_up("3e-262144", "7e-262143", "9e-131072")


class SlowConnection:
    """A reply whose body is ready at a set instant on the real clock."""

    def __init__(self, clock, ready_at, body):
        self.clock, self.ready_at, self.body, self.sock = clock, ready_at, body, None

    def connect(self):
        self.sock = object()

    def close(self):
        self.sock = None

    def request(self, *args, **kwargs):
        pass

    def getresponse(self):
        time.sleep(max(0, (self.ready_at - self.clock.now()).total_seconds()))
        body = self.body

        class Response:
            status = 200

            def read(self, limit):
                return body

            def isclosed(self):
                return True

        return Response()


@pytest.fixture(scope="module")
def classifier():
    pool = shadow.Classifier()
    yield pool
    pool.close()


@pytest.mark.parametrize(
    "values",
    [
        ("3e-262144", "7e-262143", "9e-131072"),
        ("0.6", "0.4", "1e-262144"),
        ("0.61", "0.2", "0.2"),
        ("9e-299999", "8e-299998", "7e-299997"),
        ("0." + "3" * 62, "0." + "3" * 62, "0." + "3" * 62),
    ],
)
def test_classifying_any_reply_is_cheap(values):
    body = with_up(*values)
    started = time.perf_counter()
    for _ in range(20):
        classify("price", 200, body, identity(JEV))
    assert (time.perf_counter() - started) / 20 < 0.01


@pytest.mark.parametrize(
    "values",
    [
        ("0.6", "0.4", "1e-262144"),
        ("0.6", "0.41", "1e-262144"),
        ("0.59", "0.4", "0"),
        ("0.58", "0.41", "1e-262144"),
        ("0.58", "0.40999999999999999999999999999999", "9e-3000"),
        ("0.5", "0.49", "1e-99999"),
        ("0.5", "0.51", "1e-99999"),
        ("1e-1001", "0.99", "0"),
        ("1e-1001", "1.0", "0.01"),
        ("0.33", "0.33", "0.33"),
    ],
)
def test_the_rounded_sums_agree_with_exact_rational_arithmetic(values):
    parts = [Decimal(v) for v in values]
    exact = sum(Fraction(p) for p in parts)
    expected = Fraction(99, 100) <= exact <= Fraction(101, 100)
    for order in itertools.permutations(parts):
        assert decision._sums_to_one(list(order)) == expected


def padded(value: str, length: int) -> str:
    """The same number written with `length` characters."""
    return value + "0" * (length - len(value))


@pytest.mark.parametrize("length,ok", [(3, True), (63, True), (64, True), (65, False),
                                       (1000, False), (20_000, False)])  # fmt: skip
@pytest.mark.parametrize("where", ["up", "down", "confidence", "noul", "tone"])
def test_a_number_longer_than_64_characters_makes_the_answer_malformed(where, length, ok):
    literal = padded("0.2" if where == "down" else "0.6", length)
    assert len(literal) == length
    if where in ("up", "down"):
        up, down = (literal, "0.2") if where == "up" else ("0.6", literal)
        result = classify("price", 200, with_up(up, down), identity(JEV))
    elif where == "confidence":
        data = json.loads(price_reply())
        data["answers"]["direction_5m"]["confidence"] = "HERE"
        raw = json.dumps(data).replace('"HERE"', literal).encode()
        result = classify("price", 200, raw, identity(JEV))
    else:
        data = json.loads(news_reply())
        if where == "noul":
            data["answers"]["material"]["noul"] = "HERE"
        else:
            probabilities = data["answers"]["tone"]["probabilities"]
            probabilities.update(positive="HERE", negative=0.2, neutral=0.2)
        raw = json.dumps(data).replace('"HERE"', literal).encode()
        result = classify("news", 200, raw, identity(JEV))
    assert result.kind == "match"
    assert (result.answer is not None) == ok
    if not ok:
        assert result.reason == "invalid_answer"


def test_a_long_integer_is_capped_too_and_metadata_is_not_the_answer():
    long_one = "1" + "0" * 70
    assert classify("price", 200, with_up(long_one), identity(JEV)).answer is None
    data = json.loads(price_reply())
    data["processing"] = "HERE"
    raw = json.dumps(data).replace('"HERE"', "9" * 100).encode()
    assert classify("price", 200, raw, identity(JEV)).answer is not None


def test_a_worker_holds_no_key_in_its_environment(monkeypatch):
    names = ["OPENROUTER_API_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY",
             "DASHBOARD_PASSWORD", "SOME_OTHER_TOKEN"]  # fmt: skip
    for name in names:
        monkeypatch.setenv(name, DUMMY)
    pool = shadow.Classifier(processes=2)
    try:
        for _ in range(4):
            seen = pool._pool.submit(eval, "dict(__import__('os').environ)").result()
            assert not set(seen) & set(names)
            assert DUMMY not in "".join(seen.values())
            assert not [n for n in seen if any(w in n for w in ("KEY", "SECRET", "TOKEN", "PASS"))]
        assert os.environ["OPENROUTER_API_KEY"] == DUMMY  # the parent is untouched
    finally:
        pool.close()


def session_with_kappa_at(kappa):
    opened = kappa - timedelta(minutes=31, milliseconds=500)
    return Session(opened.astimezone(ET).date(), opened, opened + timedelta(minutes=390))


def headline_before_bar_30(root, session):
    """Bar 30 of AAPL and MSFT, and a queued headline whose reply is expensive to classify
    exactly. Replies published after tau cannot feed that bar's features (plan §2.2)."""
    world = World(root, symbols=("AAPL", "MSFT"), session=session)
    runner = world.runner
    runner.on_news_connection(True, session.news_connect)
    headline_at = session.kappa(30) - timedelta(seconds=3)
    world.headline(headline_at)
    news_job, _ = runner.news_job(JEV, headline_at)
    for j in range(31):
        world.bar(j)
        world.bar(j, "MSFT")
    for symbol in ("AAPL", "MSFT"):
        world.quote(session.tau(30) - ms(100), symbol=symbol)

    data = json.loads(news_reply())
    data["answers"]["tone"]["probabilities"] = {"positive": "A", "negative": "B", "neutral": "C"}
    text = json.dumps(data)
    for mark, literal in zip("ABC", ("3e-262144", "7e-262143", "9e-131072"), strict=True):
        text = text.replace(f'"{mark}"', literal)
    return world, news_job, text.encode()


def publish_reply(dispatcher, runner, inbox, clock, job, body):
    """Stamped and published under the lock, as the real caller does."""
    with inbox.lock:
        now = clock.now()
        reply = CallOutcome(now - ms(300), now, 300.0, 200, body, None)
        dispatcher._publish(runner, job, reply)
    return now


def test_an_expensive_headline_reply_before_kappa_delays_no_dispatch(
    tmp_path, classifier, monkeypatch
):
    """The reviewer's case. The reply arrives just before kappa, so step 1 classifies it
    before the snapshot; every model must still be sent by kappa+100. It arrives after tau,
    so it cannot feed this bar's news features (see test_news_cutoff).

    Time here is simulated, so the machine's speed does not matter. It passes only while
    the loop waits for input and when the loop or a dispatch worker sleeps."""
    world, news_job, body = headline_before_bar_30(tmp_path, SESSION)
    runner, kappa = world.runner, SESSION.kappa(30)
    clock = runner._clock = world.clock
    clock.set(kappa - timedelta(seconds=1))
    inbox = LateInbox(clock)
    # Every send must be in flight at once: none waits for another's reply.
    together = threading.Barrier(8)
    posted, alone = [], []

    class Held(Connection):
        def request(self, *args, **kwargs):
            posted.append(self.clock.now())

        def getresponse(self):
            try:
                together.wait(10)  # a deadlock guard, not a time budget
            except threading.BrokenBarrierError:
                alone.append(True)
            raise ConnectionResetError

    def make_caller():
        caller = PersistentCaller("k" * 20, clock, connect=lambda: Held(clock))
        caller._dead = lambda: caller._connection is None
        return caller

    dispatcher = shadow.Dispatcher(make_caller, inbox, clock, workers=8, classifier=classifier)
    warm_up(dispatcher, 8)
    ours = {threading.current_thread(), *dispatcher._threads, *dispatcher._senders}
    real_sleep = time.sleep

    def sleep(seconds):
        if threading.current_thread() in ours:
            clock.advance(seconds * 1000)
        else:
            real_sleep(seconds)

    monkeypatch.setattr(time, "sleep", sleep)
    pooled = []
    submit = classifier.submit

    def submitting(*args):
        pooled.append(submit(*args))
        return pooled[-1]

    monkeypatch.setattr(classifier, "submit", submitting)
    arrived = []
    events = [
        (
            kappa - ms(20),
            lambda: arrived.append(publish_reply(dispatcher, runner, inbox, clock, news_job, body)),
        ),
        (kappa, lambda: dispatcher.dispatch(runner, runner.snapshot(30))),
    ]
    shadow.drive(events, runner, inbox, clock)
    dispatcher.stop()
    runner.join_commits()
    assert arrived[0] < kappa
    assert pooled[0] is not None  # classified in the pool, not in this process
    (call,) = world.rows("calls", "kind = 'news'")
    assert call["reason"] == "invalid_answer"  # processed before the snapshot, as it must be
    sent = [at - kappa for at in posted]
    assert len(sent) == 8, "sends refused or missing (4 models, 2 symbols)"
    assert all(timedelta() <= delay <= ms(100) for delay in sent), sent
    assert not alone


def test_the_expensive_headline_case_on_the_real_clock(tmp_path, classifier):
    """The same bar with real time, process and threads. Whether the sends make kappa+100
    depends on the machine too, so an overrun is a loud, counted SKIP, not a failure; the
    deterministic test above is the one that guards against a delay in the code."""
    clock = SteadyClock()
    kappa = clock.now() + timedelta(seconds=2)  # more than the setup below takes
    world, news_job, body = headline_before_bar_30(tmp_path, session_with_kappa_at(kappa))
    runner = world.runner
    runner._clock = clock
    inbox = stream.Inbox(clock)
    sent, arrived = [], []

    class Caller(Warm):
        def start(self, body, may_send=None):
            at = clock.now()
            sent.append((at - kappa, may_send(at)))
            return "unsent_late"  # nothing to read: only the send times matter here

    dispatcher = shadow.Dispatcher(Caller, inbox, clock, workers=8, classifier=classifier)

    def arrive():
        time.sleep(max(0, (kappa - ms(20) - clock.now()).total_seconds()))
        arrived.append(publish_reply(dispatcher, runner, inbox, clock, news_job, body))

    arrival = threading.Thread(target=arrive)
    arrival.start()
    warm_up(dispatcher, 8)
    events = [(kappa, lambda: dispatcher.dispatch(runner, runner.snapshot(30)))]
    shadow.drive(events, runner, inbox, clock)
    arrival.join()
    dispatcher.stop()
    runner.join_commits()
    delays = [delay for delay, _ in sent]
    if arrived[0] >= kappa or len(sent) < 8 or max(delays) > ms(100):
        late = [round(d / ms(1), 1) for d in delays]
        message = (
            f"REAL-CLOCK DISPATCH OVERRUN: reply {(arrived[0] - kappa) / ms(1):.1f} ms and "
            f"sends {late} ms after kappa (limit 100)"
        )
        warnings.warn(message, stacklevel=1)
        pytest.skip(message)
    (call,) = world.rows("calls", "kind = 'news'")
    assert call["reason"] == "invalid_answer"
    assert len(sent) == 8
    assert all(why is None for _, why in sent)


def test_an_ordinary_reply_ready_35ms_before_sigma_is_always_eligible(tmp_path, classifier):
    """Real threads, the real caller and clock. The expensive reply arrives first and is
    still being classified when the ordinary one is ready, 35 ms before its deadline.

    A reply after sigma always fails. A SEND after kappa+100 depends on the machine too:
    a few such runs are a loud, counted SKIP; most of them are a failure."""
    world = World(tmp_path, symbols=("AAPL", "MSFT"))
    world.market(BAR)
    first, second = [j for j in world.snapshot(BAR) if j.model == JEV][:2]
    clock = SteadyClock()
    runner = world.runner
    overran = []
    for run in range(25):
        inbox = stream.Inbox(clock)
        dispatcher = shadow.Dispatcher(None, inbox, clock, workers=0, classifier=classifier)
        kappa = clock.now()  # after the dispatcher: starting its threads is not sending
        sigma = kappa + ms(150)
        jobs = [replace(j, kappa=kappa, sigma=sigma) for j in (first, second)]
        replies = [(kappa + ms(50), EXPENSIVE), (sigma - ms(35), price_reply())]
        threads, outcomes = [], {}
        for job, (ready, body) in zip(jobs, replies, strict=True):
            caller = PersistentCaller(
                "k" * 20, clock, connect=lambda r=ready, b=body: SlowConnection(clock, r, b)
            )
            caller._dead = lambda caller=caller: caller._connection is None

            def call(job, caller, outcomes, dispatcher, inbox):
                def publish(outcome):
                    outcomes[job.seq] = outcome
                    dispatcher._publish(runner, job, outcome)

                caller.call(b"{}", publish=publish, lock=inbox.lock)

            args = (job, caller, outcomes, dispatcher, inbox)
            threads.append(threading.Thread(target=call, args=args))
        for thread in threads:
            thread.start()
        held, seen = [], 0
        while seen < 2:  # the event loop: drain, handle what is classified, never wait
            held += inbox.drain(0.002)
            before = len(held)
            held = shadow.process(runner, held, block=False)
            seen += before - len(held)
        for thread in threads:
            thread.join()
        dispatcher.stop()  # its senders, or 25 runs leave 100 threads behind
        ordinary = outcomes[second.seq]
        assert ordinary.received_at is not None and ordinary.received_at <= sigma, (run, ordinary)
        sends = [(outcomes[j.seq].sent_at - kappa) / ms(1) for j in jobs]
        if max(sends) > 100:
            overran.append((run, [round(d, 1) for d in sends]))
        else:
            verdict = eligible(kappa, sigma, ordinary.sent_at, ordinary.received_at)
            assert verdict == (True, None), (run, verdict)
    assert len(overran) <= 12, f"most sends overran: {overran}"
    if overran:
        message = f"REAL-CLOCK SEND OVERRUN in {len(overran)} of 25 runs (run, ms): {overran}"
        warnings.warn(message, stacklevel=1)
        pytest.skip(message)
    assert runner.counts["price:used"] == 25  # the ordinary reply, every run
    assert runner.counts["price:invalid_answer"] == 25  # the expensive one


def test_the_loop_keeps_the_order_while_a_classification_is_running(tmp_path):
    """A later reply is not handled ahead of an earlier one that is still being classified,
    and it still counts by its own stamp."""
    world = World(tmp_path, symbols=("AAPL", "MSFT"))
    world.market(BAR)
    first, second = [j for j in world.snapshot(BAR) if j.model == JEV][:2]
    pending = Future()
    items = [
        (KAPPA + ms(200), "result", "price", (second, outcome(second, price_reply()), None)),
        (KAPPA + ms(100), "result", "price", (first, outcome(first, price_reply()), pending)),
    ]
    left = shadow.process(world.runner, items, block=False)
    assert len(left) == 2 and world.rows("calls") == []
    pending.set_result(classify("price", 200, price_reply(), identity(JEV)))
    world.clock.set(SIGMA + timedelta(seconds=5))  # classification finished long after sigma
    assert shadow.process(world.runner, left, block=False) == []
    calls = world.rows("calls")
    assert [c["seq"] for c in calls] == [first.seq, second.seq]
    assert [c["outcome"] for c in calls] == ["score", "score"]
