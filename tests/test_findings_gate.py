"""Every entry point against every bad M0: nothing from the window is ever written."""

import ast
import os
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest
from plan_helpers import (
    JEV,
    NEXT_SESSION,
    SESSION,
    D,
    earlier,
    m0_body,
    pins,
    write_m0,
)

from tradebot import shadow, store
from tradebot.afterclose import after_close
from tradebot.alpaca_data import DownloadError
from tradebot.clock import SimulatedClock
from tradebot.download import Unit, download, download_unit, units
from tradebot.gate import (
    WINDOW_START_NS,
    GateError,
    Permit,
    authorize,
    load_m0,
    manifest_hash,
)
from tradebot.market import DUCKDB_CONFIG
from tradebot.runner import ModelStatus, SessionRunner
from tradebot.shadowlog import ShadowLog

WINDOW = date(2026, 11, 17)
THRESHOLD_KEY = f"{JEV}|news"


def model(body):
    return body["models"][JEV]


# Each forgery recomputes the hash, as a forger would: only the checks can catch it.
FORGERIES = {
    "zero_commit": lambda b: b.update(plan_commit="0" * 40),
    "short_commit": lambda b: b.update(plan_commit="abc123"),
    "null_probe_lines": lambda b: b.update(probe_lines=[None]),
    "empty_probe_lines": lambda b: b.update(probe_lines=[]),
    "probe_without_outcome": lambda b: b.update(probe_lines=["ok"]),
    "probe_says_other_feed": lambda b: b.update(exec_feed="iex"),
    "unknown_feed": lambda b: b.update(exec_feed="otc"),
    "panel_short": lambda b: b.update(panel=b["panel"][:3]),
    "entitlement": lambda b: b.update(news_entitlement="maybe"),
    "no_listing": lambda b: model(b).pop("endpoint_listing"),
    "empty_listing": lambda b: model(b).update(endpoint_listing=[]),
    "pin_not_by_rule": lambda b: model(b).update(tag="other/fp8", provider_name="Other"),
    "provider_mismatch": lambda b: model(b)["identity"].update(provider="Else"),
    "no_identity": lambda b: model(b).update(identity=None),
    "model_missing": lambda b: b["models"].pop(JEV),
    "placeholder_thresholds": lambda b: b.update(thresholds={"synthetic": 1}),
    "threshold_missing": lambda b: b["thresholds"].pop("b3"),
    "threshold_nan_text": lambda b: b["thresholds"][THRESHOLD_KEY].update(theta="0.5"),
    "threshold_bool": lambda b: b["thresholds"][THRESHOLD_KEY].update(theta=True),
    "comparator": lambda b: b["thresholds"][THRESHOLD_KEY].update(comparator="<"),
    "placeholder_b4": lambda b: b.update(b4_no_news={"synthetic": 1}),
    "b4_c": lambda b: b["b4_no_news"].update(C=2),
    "b4_hash": lambda b: b["b4_no_news"].update(coefficients_sha256="x"),
    "b4_missing": lambda b: b.pop("b4_no_news"),
}


def forge(root, change):
    body = m0_body()
    change(body)
    write_m0(root, body)


def outside(root):
    """A perfectly valid manifest somewhere that is not data/manifest/."""
    elsewhere = root.parent / f"{root.name}-elsewhere"
    return write_m0(elsewhere)


def link_file(root):
    (root / "manifest").mkdir()
    (root / "manifest/M0.json").symlink_to(outside(root))


def link_folder(root):
    (root / "manifest").symlink_to(outside(root).parent)


def hard_link(root):
    (root / "manifest").mkdir()
    os.link(outside(root), root / "manifest/M0.json")


def wrong_place(root):
    document = outside(root).read_bytes()
    for path in (root / "M0.json", root / "manifest/old/M0.json", root / "manifest/m0.bak"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(document)


def directory(root):
    (root / "manifest/M0.json").mkdir(parents=True)


def pipe(root):
    (root / "manifest").mkdir()
    os.mkfifo(root / "manifest/M0.json")


def duplicate_keys(root):
    path = write_m0(root)
    path.write_text(path.read_text().replace('{"manifest"', '{"manifest": "x", "manifest"', 1))


def tampered(root):
    body = m0_body()
    digest = manifest_hash(body)
    body["news_entitlement"] = "no"
    write_m0(root, body, digest)


BAD = {
    "missing": lambda root: None,
    "garbage": lambda root: write_m0(root).write_text("{"),
    "hash_mismatch": tampered,
    "symlinked_file": link_file,
    "symlinked_folder": link_folder,
    "hard_link": hard_link,
    "out_of_tree": wrong_place,
    "a_directory": directory,
    "a_pipe": pipe,
    "duplicate_keys": duplicate_keys,
} | {f"forged_{name}": lambda root, c=c: forge(root, c) for name, c in FORGERIES.items()}


@pytest.mark.parametrize("name", BAD)
def test_every_bad_manifest_is_refused(tmp_path, name):
    root = tmp_path / "data"
    root.mkdir()
    BAD[name](root)
    with pytest.raises(GateError):
        load_m0(root)
    assert authorize(root, smoke=False).m0 is None


class Source:
    def pages(self, kind, params):
        raise AssertionError("no request may be made")


def never(*args, **kwargs):
    raise AssertionError("must not be reached")


def lib_download(p):
    download(units(["bars"], ["iex"], ["AAPL"], [WINDOW]), Source(), p)


def lib_download_unit(p):
    download_unit(Unit("quotes", "sip", "AAPL", WINDOW), Source(), p)


def lib_after_close(p):
    after_close(p, SESSION, [SESSION], Source(), None, SESSION.close + timedelta(hours=1))


def lib_run_session(p):
    shadow.run_session(
        p, SESSION, [SESSION], {"AAPL": earlier()}, "k", SimulatedClock(SESSION.open), [30],
        ["AAPL"], never, make_caller=never, smoke_pins=pins(),
    )  # fmt: skip


def lib_runner(p):
    SessionRunner(
        p, SESSION, None, None, None, {}, SimulatedClock(), "r", [SESSION], smoke_pins=pins()
    )


def lib_snapshot_row(p):
    row = {"run_id": "r", "session": SESSION.day.isoformat(), "symbol": "AAPL", "i": 30}
    ShadowLog(p).add("snapshots", row)


def lib_window_call_row(p):
    ShadowLog(p).add("calls", {"run_id": "r", "session": SESSION.day.isoformat()})


def lib_disguised_row(p):
    """A pre-window session label on a window timestamp."""
    row = {"run_id": "r", "session": "2026-10-15", "event": "x", "at": SESSION.open}
    ShadowLog(p).add("events", row)


def lib_write_table(p):
    one = D("1")
    rows = [("AAPL", WINDOW_START_NS, one, one, one, one, 1, one, WINDOW_START_NS)]
    store.write_table(p, p.paths.market / "x.parquet", store.BARS, [rows])


def lib_recorder(p):
    recorder = store.Recorder(p, p.paths.shadow / "recorded", "r")
    ns = WINDOW_START_NS
    recorder.add("news", ("1", "AAPL", ns - 1, ns - 1, "h", "s", ns))
    recorder.flush()


LIBRARY = [
    lib_download, lib_download_unit, lib_after_close, lib_run_session, lib_runner,
    lib_snapshot_row, lib_window_call_row, lib_disguised_row, lib_write_table, lib_recorder,
]  # fmt: skip
COMMANDS = {
    "run": ["run"],
    "after-close": ["after-close"],
    "download": ["download", "--start", "2026-11-16", "--end", "2026-11-17"],
    "download-smoke": ["download", "--start", "2026-11-17", "--end", "2026-11-17", "--smoke"],
    "smoke": ["smoke", "--smoke", "--date", "2026-11-17"],
}


def nothing_written(root):
    assert not list(root.rglob("*.parquet"))
    assert not list(root.rglob("model_status.json"))
    for path in root.rglob("*.duckdb"):
        with duckdb.connect(str(path), config=DUCKDB_CONFIG) as db:
            for (table,) in db.execute("SHOW TABLES").fetchall():
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table


@pytest.mark.parametrize("name", BAD)
def test_no_library_entry_point_passes_a_bad_manifest(tmp_path, name):
    for n, entry in enumerate(LIBRARY):
        root = tmp_path / str(n)
        root.mkdir()
        BAD[name](root)
        with pytest.raises(GateError):
            entry(authorize(root, smoke=False))
        nothing_written(root)


@pytest.mark.parametrize("entry", LIBRARY)
def test_smoke_never_passes_even_with_a_valid_m0(tmp_path, entry):
    write_m0(tmp_path)
    with pytest.raises(GateError):
        entry(authorize(tmp_path, smoke=True))
    nothing_written(tmp_path)


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("name", BAD)
def test_no_command_passes_a_bad_manifest(tmp_path, monkeypatch, capsys, name, command):
    monkeypatch.setenv("APCA_API_KEY_ID", "PKSYNTHETIC")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "synthetic-secret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-synthetic")
    for target in ("AlpacaData", "api_get"):
        monkeypatch.setattr(shadow, target, never)
    root = tmp_path / "data"
    root.mkdir()
    BAD[name](root)
    assert shadow.main(["--data", str(root), *COMMANDS[command]]) == 2
    assert "refused" in capsys.readouterr().err
    nothing_written(root)


def test_a_permit_cannot_be_made_by_hand(tmp_path):
    with pytest.raises(GateError):
        Permit(None, authorize(tmp_path, False).paths, None, "")


def test_an_evaluation_run_cannot_bring_its_own_pins(tmp_path):
    write_m0(tmp_path)
    p = authorize(tmp_path, smoke=False)
    status = ModelStatus(p, p.m0.sha256, p.m0.models)
    with pytest.raises(GateError, match="M0 only"):
        SessionRunner(
            p, SESSION, status, None, None, {}, SimulatedClock(), "r", [SESSION, NEXT_SESSION],
            smoke_pins=pins(),
        )  # fmt: skip


def test_smoke_output_cannot_be_redirected_into_the_evaluation_data(tmp_path):
    p = authorize(tmp_path, smoke=True)
    real = authorize(tmp_path, smoke=False)
    (p.paths.market / "bars").symlink_to(real.paths.market)
    one = D("1")
    rows = [("AAPL", 0, one, one, one, one, 1, one, 0)]
    with pytest.raises(GateError):
        store.write_table(p, p.paths.market / "bars/x.parquet", store.BARS, [rows])
    assert not list(real.paths.market.rglob("*.parquet"))


def row(ts: str) -> dict:
    one = D("1")
    return {"t": ts, "o": one, "h": one, "l": one, "c": one, "v": 1, "vw": one,
            "bp": one, "ap": one, "bs": 1, "as": 1}  # fmt: skip


# The request for 2026-11-16 runs from 09:30:00 to 15:59:00 (bars) or 16:00:00 (quotes).
@pytest.mark.parametrize(
    "kind,ts,inside",
    [
        ("bars", "2026-11-16T14:29:59.999999999Z", False),
        ("bars", "2026-11-16T14:30:00Z", True),
        ("bars", "2026-11-16T20:59:00Z", True),
        ("bars", "2026-11-16T20:59:00.000000001Z", False),
        ("bars", "2026-11-17T14:30:00Z", False),
        ("quotes", "2026-11-16T21:00:00Z", True),
        ("quotes", "2026-11-16T21:00:00.000000001Z", False),
        ("quotes", "2026-11-17T05:00:00Z", False),
        ("quotes", "2026-10-01T15:00:00Z", False),
    ],
)
@pytest.mark.parametrize("armed", [False, True])
def test_a_response_cannot_carry_rows_outside_the_request(tmp_path, kind, ts, inside, armed):
    if armed:
        write_m0(tmp_path)
    p = authorize(tmp_path, smoke=False)

    class Pages:
        def pages(self, *_):
            yield [row(ts)]

    unit = Unit(kind, "iex", "AAPL", date(2026, 11, 16))
    if inside:
        assert download_unit(unit, Pages(), p) == 1
    else:
        with pytest.raises(DownloadError, match="outside"):
            download_unit(unit, Pages(), p)
        assert not list(tmp_path.rglob("*.parquet"))


def test_only_gated_writers_exist():
    """Structure: Parquet is written in store.py and DuckDB in shadowlog.py (both ask a
    permit); permits are made in gate.py; nothing in shadow code uses the old writers."""
    package = Path(shadow.__file__).parent
    names = ["shadow", "runner", "stream", "alpaca_data", "download", "afterclose", "store",
             "shadowlog", "gate", "redact"]  # fmt: skip
    for name in names:
        text = (package / f"{name}.py").read_text()
        tree = ast.parse(text)
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not used & {"write_parquet", "DecisionLog", "to_parquet"}, name
        if name != "store":
            assert "COPY " not in text, name
        if name not in ("shadowlog", "store"):
            assert "duckdb" not in used, name
        if name != "gate":
            assert "Permit(" not in text and "_ISSUED" not in used, name
