"""Round 2: each defect class closed structurally, with generated cases."""

import ast
import copy
import itertools
import json
import threading
from datetime import UTC, date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from plan_helpers import (
    JEV,
    SESSION,
    World,
    eligible,
    identity,
    m0_body,
    ms,
    outcome,
    pins,
    price_reply,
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
from tradebot.alpaca_data import parse_calendar
from tradebot.clock import SimulatedClock
from tradebot.decision import PINNED_MODELS, PersistentCaller, classify
from tradebot.gate import GateError, authorize, load_m0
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
               "touch", "unlink", "rmtree", "rename", "symlink", "link", "hardlink_to",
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
        "shutil.rmtree(p)",
    ],  # fmt: skip
)
def test_the_writer_scan_sees_each_construct(code):
    assert writes(code)


def test_store_writers_take_a_permit_first():
    tree = ast.parse((SRC / "store.py").read_text())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    writing = {n for n, f in functions.items() if set(writes(ast.unparse(f))) - {"duckdb.connect"}}
    assert writing == {"write_table", "write_once", "write_json", "discard"}
    for name in writing:
        assert functions[name].args.args[0].arg == "permit", name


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


@pytest.mark.parametrize("name", ["status", "message", "warnings", "choices", "output", "x"])
def test_an_unknown_envelope_field_is_no_answer(name):
    data = json.loads(price_reply())
    data[name] = "anything"
    result = classify("price", 200, json.dumps(data).encode(), identity(JEV))
    assert (result.kind, result.answer, result.reason) == ("match", None, "unknown_field_in_body")


def test_the_documented_envelope_is_accepted():
    data = json.loads(price_reply())
    data |= {"id": "gen-dec-1", "annotations": []}
    data["usage"] |= {"is_byok": False, "cost_details": {"upstream_inference_cost": 0}}
    assert classify("price", 200, json.dumps(data).encode(), identity(JEV)).answer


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
