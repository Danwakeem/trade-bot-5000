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
    call,
    insert,
    make_shadow,
)

from tradebot.dashboard import allow, snapshot
from tradebot.dashboard.summary import Summaries, build, day_status, outcome_of
from tradebot.market import DUCKDB_CONFIG


def summarize(shadow, now=NOW):
    return Summaries(shadow, now=lambda: now).get()


def test_the_summary_counts_activity(tmp_path):
    summary = summarize(make_shadow(tmp_path))
    assert summary["data_ok"] is True
    model = summary["models"][0]
    assert model["model"] == MODEL and model["status"] == "active"
    assert model["price_calls"]["total"] == 3
    assert model["price_calls"]["used"] == 2 and model["price_calls"]["timeout"] == 1
    assert model["news_calls"]["refusal"] == 1
    assert model["price_latency"] == {"p50_ms": 200.0, "p95_ms": 290.0, "max_ms": 300.0}
    assert model["served"] == [
        {"served_model": "typesafe/jev-1.14-20261014", "provider": "TypeSafe", "calls": 3}
    ]
    assert model["decisions"] == {"answered": 1, "unanswered": 1}
    assert model["judgments"] == 1
    assert summary["spend"]["today_usd"] == pytest.approx(0.004)
    assert summary["coverage"] == {
        "sample_days": 1, "sample_days_target": 20, "trades": None, "trades_target": 300,
    }  # fmt: skip
    assert summary["news"][0]["dropped_pairs"] == 1
    assert [d["date"] for d in summary["history"]] == [DAY, "2026-12-01"]
    earlier = summary["history"][1]
    assert earlier["status"] == "sample" and earlier["coverage"]["symbols_passing"] == 1
    assert earlier["cases"] == {"records": 3000, "decidable": 2500, "support": 2000, "outage": 3}
    assert {"event": "other", "count": 1} in summary["today"]["events"]


def test_nothing_from_forbidden_columns_or_fields_reaches_the_summary(tmp_path):
    shadow = make_shadow(tmp_path)
    with duckdb.connect(str(shadow / "decisions.duckdb"), config=DUCKDB_CONFIG) as db:
        # Hostile upstream text in the two name fields that are shown.
        call(db, 9, served="pnl=+12.5%", provider="123.45")
        insert(db, "events", run_id="r1", session=DAY, event="pnl_report", detail="12.5")
    text = json.dumps(summarize(shadow))
    assert POISON_TEXT not in text and "987654" not in text and str(POISON_NUMBER) not in text
    assert "12.5" not in text and "123.45" not in text and "pnl" not in text
    assert "unrecognised" in text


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
def test_a_field_that_is_not_listed_is_refused(tmp_path, where, extra):
    summary = copy.deepcopy(summarize(make_shadow(tmp_path)))
    target = summary
    for key in where:
        target = target[key]
    target[extra] = 1.0
    with pytest.raises(allow.NotAllowed):
        allow.enforce(summary)


@pytest.mark.parametrize(
    "where, value",
    [
        (("spend", "total_usd"), -3.5),  # a negative amount could only be a result
        (("spend", "total_usd"), float("nan")),
        (("today", "status"), "up 3%"),
        (("models", 0, "status"), "profitable"),
        (("coverage", "trades"), -1),
        (("models", 0, "judgments"), 0.5),
        (("generated_at",), "yesterday"),
    ],
)
def test_a_value_of_another_kind_is_refused(tmp_path, where, value):
    summary = copy.deepcopy(summarize(make_shadow(tmp_path)))
    target = summary
    for key in where[:-1]:
        target = target[key]
    target[where[-1]] = value
    with pytest.raises(allow.NotAllowed):
        allow.enforce(summary)


def test_build_itself_enforces_the_list(tmp_path, monkeypatch):
    monkeypatch.setitem(allow.SUMMARY, "coverage", {"sample_days": allow.COUNT})
    with pytest.raises(allow.NotAllowed):
        build(make_shadow(tmp_path), None, NOW, None, True)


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
    allow.enforce(json.loads(path.read_text()))
