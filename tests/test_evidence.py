"""Every file the recorder and the after-close job write is accounted for as evidence."""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from study_helpers import CALENDAR, DAYS, Study, no_b4
from test_shadow import _one_session_end_to_end

from tradebot import evaluate, sealed, status, store
from tradebot.afterclose import after_close
from tradebot.alpaca_data import parse_calendar
from tradebot.clock import SteadyClock
from tradebot.gate import GateError, authorize
from tradebot.shadowlog import TABLES, ShadowLog


class EmptyPages:
    """Alpaca history with nothing in it: the real download writers still write."""

    def pages(self, kind, params):
        yield []


def written(root) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_every_file_the_real_writers_create_is_recognised(tmp_path, monkeypatch):
    """The shadow runner end to end, then the real after-close job and its downloads."""
    _one_session_end_to_end(tmp_path, monkeypatch, SteadyClock())
    permit = authorize(tmp_path, smoke=False)
    (folder,) = (permit.paths.shadow / "recorded").glob("date=*")
    day = date.fromisoformat(folder.name.removeprefix("date="))
    (session,) = parse_calendar([{"date": day.isoformat(), "open": "09:30", "close": "16:00"}])
    log = ShadowLog(permit)
    after_close(
        permit, session, [session], EmptyPages(), log, session.close + timedelta(hours=1),
        symbols=("AAPL",), report=lambda line: None,
    )  # fmt: skip
    rows = {t for t in TABLES if log.rows(f"SELECT count(*) AS n FROM {t}")[0]["n"]}
    log.close()
    assert {"runs", "snapshots", "snapshot_commits", "calls", "decisions"} <= rows

    matched = set()
    for name in written(tmp_path):
        if name.startswith("manifest/"):  # M0: made before any session
            continue
        mine = [p for p, _ in sealed.SESSION_FILES if re.fullmatch(p, name)]
        other = [p for p in sealed.OTHER_FILES if re.fullmatch(p, name)]
        assert len(mine) + len(other) == 1, f"a writer's file is not in sealed's lists: {name}"
        matched.update(mine)
        if mine:
            assert re.fullmatch(mine[0], name)[1] == day.isoformat(), name
    assert matched == {p for p, _ in sealed.SESSION_FILES}  # every writer was exercised
    assert sealed.file_days(permit.paths) == sealed.file_days(permit.paths, True) == {day}


def recorded_part(study, day, kind):
    """A genuine live part file, written by the recorder where the runner puts it."""
    recorder = store.Recorder(
        study.permit, study.paths.shadow / "recorded" / f"date={day.isoformat()}", "run"
    )
    t = store.to_ns(next(s for s in CALENDAR if s.day == day).open)
    one = Decimal(1)
    row = {
        "bars": ("AAPL", t, one, one, one, one, 1, one, t, t),
        "quotes": ("AAPL", t, one, one, t, 0, 1, 1, True, t),
        "news": ("1", "AAPL", t, t, "Synthetic", "s", t),
    }[kind]
    recorder.add(kind, row)
    recorder.flush()


@pytest.mark.parametrize("kind", ["bars", "quotes", "news"])
def test_a_recorder_only_first_session_refuses_before_any_evaluation(tmp_path, kind):
    study = Study(tmp_path, no_b4())
    recorded_part(study, DAYS[0], kind)
    study.session(DAYS[1])
    study.m2()
    after = datetime(DAYS[1].year, DAYS[1].month, DAYS[1].day, 22, tzinfo=UTC)  # its close
    with pytest.raises(GateError, match=status.NO_COVERAGE):
        evaluate.evaluate(study.root, CALENDAR, after, lambda line: None, ("AAPL",), replicates=1)
    book = evaluate.ledger.load(study.permit)
    assert not book.evaluations() and book.trigger is None


def test_downloaded_quote_history_alone_does_not_start_the_study(tmp_path):
    study = Study(tmp_path, no_b4())
    study.quotes(DAYS[0], [])
    assert sealed.file_days(study.paths) == {DAYS[0]}
    assert sealed.file_days(study.paths, live_only=True) == set()
