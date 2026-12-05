"""The allow-list, the summary and the dashboard's use of the recorder's log."""

import copy
import hashlib
import json
import re
import subprocess
import sys
import textwrap
import time
from datetime import timedelta
from pathlib import Path

import duckdb
import pytest
from dashboard_helpers import (
    DAY,
    MODEL,
    NOW,
    POISON_NUMBER,
    POISON_TEXT,
    PROVIDER,
    SERVED,
    call,
    coverage_record,
    insert,
    make_shadow,
)

from tradebot.dashboard import allow, snapshot
from tradebot.dashboard.summary import Summaries, day_status, outcome_of
from tradebot.market import DUCKDB_CONFIG
from tradebot.shadowlog import TABLES


def summarize(shadow, now=NOW):
    """As the server sends it."""
    summaries = Summaries(shadow, now=lambda: now)
    return allow.sanitize(summaries.get(), summaries.identities())


def test_the_summary_counts_activity(tmp_path):
    summary = summarize(make_shadow(tmp_path))
    assert summary["data_ok"] is True
    model = summary["models"][0]
    assert model["model"] == MODEL and model["status"] == "active"
    assert model["price_calls"]["total"] == 3
    assert model["price_calls"]["used"] == 2 and model["price_calls"]["timeout"] == 1
    assert model["news_calls"]["refusal"] == 1
    assert model["price_latency"] == {"p50_ms": 200.0, "p95_ms": 290.0, "max_ms": 300.0}
    assert model["served"] == [{"served_model": SERVED, "provider": PROVIDER, "calls": 3}]
    assert summary["dropped"] == 0
    assert model["decisions"] == {"answered": 1, "unanswered": 1}
    assert model["judgments"] == 1
    assert summary["spend"]["today_usd"] == pytest.approx(0.004)
    assert summary["coverage"] == {
        "sample_days": 1, "sample_days_target": 20, "trades_target": 300,
        "official": None, "strategies": [],
    }  # fmt: skip
    assert summary["news"][0]["dropped_pairs"] == 1
    assert [d["date"] for d in summary["history"]] == [DAY, "2026-12-01"]
    earlier = summary["history"][1]
    assert earlier["status"] == "sample" and earlier["coverage"]["symbols_passing"] == 1
    assert earlier["cases"] == {"records": 3000, "decidable": 2500, "support": 2000, "outage": 3}
    assert {"event": "other", "count": 1} in summary["today"]["events"]


def test_only_counts_are_taken_from_the_evaluators_readiness_file(tmp_path):
    shadow = make_shadow(tmp_path)
    entry = {"model": MODEL, "variant": "news", "trades": 7, "sample_days": 2}
    record = {"official": False, "label": POISON_TEXT, "pnl": POISON_NUMBER}
    record["strategies"] = [entry | {"status": "collecting", "net_bps": POISON_NUMBER}]
    (shadow / "readiness.json").write_text(json.dumps(record))
    summaries = Summaries(shadow, now=lambda: NOW)
    sent = allow.sanitize(summaries.get(), summaries.identities())
    assert sent["coverage"]["strategies"] == [entry] and sent["coverage"]["official"] is False
    assert str(POISON_NUMBER) not in json.dumps(sent) and sent["dropped"] == 0
    record["strategies"] = [entry | {"trades": 1.5}, entry | {"model": POISON_TEXT}]
    (shadow / "readiness.json").write_text(json.dumps(record))
    summaries = Summaries(shadow, now=lambda: NOW)
    sent = allow.sanitize(summaries.get(), summaries.identities())
    assert sent["coverage"]["strategies"] == [] and sent["dropped"] == 2


@pytest.mark.parametrize(
    "name", ["readiness.json", "model_status.json", "coverage/2026-12-01.json"]
)
def test_a_json_file_with_a_duplicate_key_is_not_read_at_all(tmp_path, name):
    shadow = make_shadow(tmp_path)
    entry = {"model": MODEL, "variant": "news", "trades": 7, "sample_days": 2}
    (shadow / "readiness.json").write_text(json.dumps({"official": False, "strategies": [entry]}))
    before = summarize(shadow)
    path = shadow / name
    # The same content with one key repeated: refused whole, not merged.
    text = path.read_text()
    key, value = next(iter(json.loads(text).items()))
    path.write_text("{" + f"{json.dumps(key)}: {json.dumps(value)}, " + text[1:])
    after = summarize(shadow)
    if name == "readiness.json":
        assert before["coverage"]["strategies"] and not after["coverage"]["strategies"]
    elif name == "model_status.json":
        assert {m["status"] for m in after["models"]} == {"unknown"}
    else:
        assert before["coverage"]["sample_days"] == 1 and after["coverage"]["sample_days"] == 0


def test_nothing_from_forbidden_columns_or_fields_reaches_the_summary(tmp_path):
    shadow = make_shadow(tmp_path)
    with duckdb.connect(str(shadow / "decisions.duckdb"), config=DUCKDB_CONFIG) as db:
        # Hostile upstream text in the two name fields that are shown.
        call(db, 9, served="pnl=+12.5%", provider="123.45")
        insert(db, "events", run_id="r1", session=DAY, event="pnl_report", detail="12.5")
    text = json.dumps(summarize(shadow))
    assert POISON_TEXT not in text and "987654" not in text and str(POISON_NUMBER) not in text
    assert "12.5" not in text and "123.45" not in text and "pnl" not in text
    assert "mismatch" in text


def _names(spec):
    if isinstance(spec, allow.Maybe):
        spec = spec.spec
    if isinstance(spec, list):
        spec = spec[0]
    if isinstance(spec, dict):
        for name, inner in spec.items():
            yield name
            yield from _names(inner)


def test_the_allow_list_names_no_result_statistic_threshold_score_or_price():
    forbidden = re.compile(
        r"pnl|p_and_l|profit|loss|return|gain|equity|balance|price(?!_calls|_latency)|bid|ask|"
        r"p_value|pvalue|statistic|sharpe|edge|theta|threshold|score|prob|signal|buy|sell|"
        r"material|tone|noul|feature"
    )
    assert [n for n in _names(allow.SUMMARY) if forbidden.search(n)] == []


@pytest.mark.parametrize(
    "where, extra",
    [
        ((), "pnl"),
        (("today",), "day_return"),
        (("models", 0), "threshold"),
        (("models", 0, "price_latency"), "p_value"),
        (("history", 0), "pnl_usd"),
        (("coverage",), "mean_return"),
        (("spend",), "net_pnl_usd"),
    ],
)
def test_a_field_that_is_not_listed_is_dropped_and_counted(tmp_path, where, extra):
    shadow = make_shadow(tmp_path)
    identities = Summaries(shadow).identities()
    payload = copy.deepcopy(Summaries(shadow, now=lambda: NOW).get())
    target = payload
    for key in where:
        target = target[key]
    target[extra] = 4321.5
    sent = allow.sanitize(payload, identities)
    assert extra not in json.dumps(sent) and "4321" not in json.dumps(sent)
    assert sent["dropped"] >= 1


def values(sent):
    if isinstance(sent, dict | list):
        for inner in sent.values() if isinstance(sent, dict) else sent:
            yield from values(inner)
    else:
        yield sent


@pytest.mark.parametrize(
    "where, value",
    [
        (("spend", "total_usd"), -3.5),  # a negative amount could only be a result
        (("spend", "total_usd"), float("nan")),
        (("spend", "today_usd"), 4321.5),
        (("today", "status"), "up 3%"),
        (("today", "date"), "2026-13-45"),
        (("models", 0, "status"), "profitable"),
        (("models", 0, "price_latency", "max_ms"), 43219.5),
        (("models", 0, "served", 0, "served_model"), "Synthetic return plus twelve"),
        (("models", 0, "served", 0, "provider"), "Other"),
        (("coverage", "trades_target"), -1),
        (("models", 0, "judgments"), 0.5),
        (("history", 0, "cases", "support"), 4321),
        (("generated_at",), "yesterday"),
    ],
)
def test_a_value_outside_its_type_is_dropped_and_counted(tmp_path, where, value):
    shadow = make_shadow(tmp_path)
    identities = Summaries(shadow).identities()
    payload = copy.deepcopy(Summaries(shadow, now=lambda: NOW).get())
    target = payload
    for key in where[:-1]:
        target = target[key]
    target[where[-1]] = value
    sent = allow.sanitize(payload, identities)
    assert sent["dropped"] >= 1
    json.dumps(sent, allow_nan=False)
    assert value not in list(values(sent))


def test_without_a_readable_m0_every_served_identity_is_unknown(tmp_path):
    shadow = make_shadow(tmp_path)
    (tmp_path / "manifest" / "M0.json").write_text("{}")
    served = summarize(shadow)["models"][0]["served"]
    assert served == [{"served_model": "unknown", "provider": "unknown", "calls": 3}]


# --- generated: results in every field of the source ------------------------------------
#
# Values shaped like results, outside what any activity field can be: signed, huge, or
# text. (A number inside an activity field's own range cannot be told from activity.)

TEXT_POISONS = ("Synthetic return plus 43219", "-43219.875", "43219.875")
NUMBER_POISONS = (43219.875, -43219.875, 43219, -43219)
SOURCE_COLUMNS = [
    (table, column, kind)
    for table, columns in TABLES.items()
    for column, kind in columns.items()
    if kind in ("VARCHAR", "BIGINT", "DOUBLE")
]


def assert_clean(shadow):
    text = json.dumps(summarize(shadow), allow_nan=False)
    assert "43219" not in text and "Synthetic return" not in text, text


@pytest.mark.parametrize("table, column, kind", SOURCE_COLUMNS)
def test_no_result_in_any_log_column_comes_out(tmp_path, table, column, kind):
    shadow = make_shadow(tmp_path)
    log = shadow / "decisions.duckdb"
    with duckdb.connect(str(log), config=DUCKDB_CONFIG) as db:
        insert(db, "snapshot_commits", run_id="r1", session=DAY, i=30)
    poisons = {
        "VARCHAR": TEXT_POISONS,
        "BIGINT": (43219, -43219),
        "DOUBLE": NUMBER_POISONS,
    }[kind]
    for poison in poisons:
        with duckdb.connect(str(log), config=DUCKDB_CONFIG) as db:
            db.execute(f'UPDATE {table} SET "{column}" = ?', [poison])
        assert_clean(shadow)


def test_no_result_in_a_call_usage_cost_comes_out(tmp_path):
    shadow = make_shadow(tmp_path)
    log = shadow / "decisions.duckdb"
    for poison in (*NUMBER_POISONS, *TEXT_POISONS):
        with duckdb.connect(str(log), config=DUCKDB_CONFIG) as db:
            db.execute("UPDATE calls SET usage = ?", [json.dumps({"cost": poison})])
        sent = summarize(shadow)
        assert sent["spend"]["today_usd"] == 0 and sent["dropped"] >= 4
        assert_clean(shadow)


def leaves(value, path=()):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from leaves(inner, (*path, key))
    else:
        yield path


STATE_FILE = {"m0": "x", "first_snapshot": "x", "models": {MODEL: {"status": "active"}}}
SOURCE_LEAVES = [("coverage/2026-12-01.json", p) for p in leaves(coverage_record())] + [
    ("model_status.json", p) for p in leaves(STATE_FILE)
]


@pytest.mark.parametrize("name, path", SOURCE_LEAVES)
def test_no_result_in_any_json_field_comes_out(tmp_path, name, path):
    shadow = make_shadow(tmp_path)
    original = coverage_record() if name.startswith("coverage") else STATE_FILE
    for poison in (*NUMBER_POISONS, *TEXT_POISONS):
        document = copy.deepcopy(original)
        target = document
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = poison
        (shadow / name).write_text(json.dumps(document))
        assert_clean(shadow)


@pytest.mark.parametrize(
    "reason, word",
    [
        (None, "used"), ("timeout", "timeout"), ("error_in_body", "refusal"),
        ("after_sigma", "late"), ("http_429", "http_error"), ("client_error:X", "other"),
        ("unsent_no_connection", "not_sent"), ("invalid_answer", "invalid_answer"),
        ("model_frozen", "model_frozen"), ("pnl 4", "other"),
    ],
)  # fmt: skip
def test_reasons_become_fixed_words(reason, word):
    assert outcome_of(reason) == word


def test_day_statuses():
    day = NOW.date()
    quiet = NOW - timedelta(minutes=30)
    assert day_status(day, NOW, 1, None, NOW) == "running"
    assert day_status(day, NOW, 1, None, quiet) == "stalled"
    assert day_status(day, NOW, 0, None, None) == "missed"
    assert day_status(day, NOW.replace(hour=13), 0, None, None) == "waiting"
    assert day_status(day, NOW.replace(hour=22), 1, None, quiet) == "closed"
    assert day_status(day, NOW, 1, {"sample_day": False, "resolved": False}, None) == "pending"
    assert day_status(day, NOW, 1, {"sample_day": False, "resolved": True}, None) == "excluded"
    assert day_status(day, NOW, 1, {"unsealable": True}, None) == "unsealable"
    assert day_status(day - timedelta(days=1), NOW, 0, None, None) == "missed"


def test_no_data_yet(tmp_path):
    summary = summarize(tmp_path / "nothing")
    assert summary["history"] == [] and summary["today"]["status"] == "waiting"
    assert summary["data_ok"] is True and summary["data_as_of"] is None
    assert not (tmp_path / "nothing").exists()


def tree(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_the_shadow_directory_is_never_opened_by_duckdb_or_written(tmp_path, monkeypatch):
    shadow = make_shadow(tmp_path)
    before = tree(shadow)
    opened = []
    real = duckdb.connect

    def connect(database=":memory:", *args, **kwargs):
        opened.append(str(database))
        return real(database, *args, **kwargs)

    monkeypatch.setattr(duckdb, "connect", connect)
    assert summarize(shadow)["models"][0]["price_calls"]["total"] == 3
    assert opened and not [p for p in opened if p.startswith(str(tmp_path))]
    assert tree(shadow) == before


def test_a_torn_copy_keeps_the_last_good_view(tmp_path):
    shadow = make_shadow(tmp_path)
    ticks = iter(range(0, 10_000, 100))
    summaries = Summaries(shadow, now=lambda: NOW, monotonic=lambda: next(ticks))
    good = summaries.get()
    (shadow / "decisions.duckdb").write_bytes(b"torn" * 100)
    bad = summaries.get()
    assert bad["data_ok"] is False and bad["models"] == good["models"]


def test_the_summary_is_cached_between_refreshes(tmp_path, monkeypatch):
    summaries = Summaries(make_shadow(tmp_path), now=lambda: NOW, monotonic=lambda: 5.0)
    copies = []
    real = snapshot.opened
    monkeypatch.setattr(snapshot, "opened", lambda log: copies.append(1) or real(log))
    for _ in range(20):
        summaries.get()
    assert len(copies) == 1


# A fake recorder in its own process, because DuckDB's file lock is between processes. It
# holds the log read-write like a session, commits all the time and, like the next job to
# start, closes and reopens it again and again. Any lock held on the log would fail it.
RECORDER = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    import duckdb
    log, stop = sys.argv[1], Path(sys.argv[2])
    committed = reopened = 0
    slowest = 0.0
    while not stop.exists():
        db = duckdb.connect(log)  # raises if anyone holds a lock on the log
        reopened += 1
        until = time.monotonic() + 0.05
        while time.monotonic() < until:
            started = time.monotonic()
            db.execute("INSERT INTO events (session, event) VALUES ('2026-12-02', 'tick')")
            slowest = max(slowest, time.monotonic() - started)
            committed += 1
            if committed == 5:
                print("ready", flush=True)
        db.close()
    print(committed, reopened, slowest)
    """
)


def test_reading_during_a_live_session_never_blocks_the_recorder(tmp_path):
    shadow = make_shadow(tmp_path)
    stop = tmp_path / "stop"
    recorder = subprocess.Popen(
        [sys.executable, "-c", RECORDER, str(shadow / "decisions.duckdb"), str(stop)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert recorder.stdout.readline() == "ready\n"
        reads, good = 0, 0
        summaries = Summaries(shadow, refresh_s=0, now=lambda: NOW)
        until = time.monotonic() + 3
        while time.monotonic() < until:
            good += summaries.get()["data_ok"]
            reads += 1
        assert recorder.poll() is None, "the recorder stopped while the dashboard was reading"
    finally:
        stop.touch()
        out, errors = recorder.communicate(timeout=30)
    assert recorder.returncode == 0, errors
    committed, reopened, slowest = out.split()
    assert int(committed) > 50 and int(reopened) > 10 and reads > 5
    assert good > 0, "no copy was ever readable"
    assert float(slowest) < 2.0


def test_a_live_writers_rows_are_visible_in_the_copy(tmp_path):
    shadow = make_shadow(tmp_path)
    writer = duckdb.connect(str(shadow / "decisions.duckdb"), config=DUCKDB_CONFIG)
    try:
        call(writer, 50)  # committed, still in the WAL
        assert snapshot.wal(shadow / "decisions.duckdb").exists()
        assert summarize(shadow)["models"][0]["price_calls"]["total"] == 4
    finally:
        writer.close()


def test_the_frontend_fixture_is_an_allowed_summary():
    """web/src/fixture.json stands in for the API in the frontend tests."""
    path = Path(__file__).parents[1] / "web" / "src" / "fixture.json"
    fixture = json.loads(path.read_text())
    identities = {MODEL: (SERVED, PROVIDER)}
    assert allow.sanitize(fixture, identities) == fixture and fixture["dropped"] == 0
