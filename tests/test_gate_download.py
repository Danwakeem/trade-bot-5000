"""No window data or shadow snapshot without M0; smoke never reaches evaluation data."""

import json
import os
from datetime import date, datetime, time, timedelta

import pytest
from plan_helpers import DAY, SESSION, D, permit

from tradebot import shadow, store
from tradebot.afterclose import (
    SealError,
    after_close,
    case_status,
    seal_path,
    sealed_completions,
    session_units,
    summary_path,
)
from tradebot.alpaca_data import AlpacaData, DownloadError, parse_calendar
from tradebot.download import Unit, download, units
from tradebot.gate import GateError, authorize, open_paths
from tradebot.market import ET
from tradebot.shadowlog import ShadowLog

WINDOW = date(2026, 11, 17)
BEFORE = date(2026, 11, 16)
FAKE_KEYS = {
    "APCA_API_KEY_ID": "PKFAKEFAKE",
    "APCA_API_SECRET_KEY": "fake-secret",
    "APCA_API_BASE_URL": "https://paper-api.alpaca.markets",
    "OPENROUTER_API_KEY": "sk-or-fake",
}


class Source:
    """Fake historical pages."""

    def __init__(self, rows=None, fail=()):
        self.calls, self.rows, self.fail = [], rows or {}, set(fail)

    def pages(self, kind, params):
        self.calls.append((kind, params))
        if (kind, params.get("feed"), params["symbols"]) in self.fail:
            yield []
            raise DownloadError("request failed (500)")
        yield from self.rows.get(kind, [[]])


def never():
    raise AssertionError("no source may be built for a refused request")


def test_window_dates_need_a_valid_m0(tmp_path):
    unarmed = authorize(tmp_path, smoke=False)
    wanted = units(["bars", "quotes", "news"], ["iex", "sip"], ["AAPL"], [BEFORE, WINDOW])
    with pytest.raises(GateError, match="M0 does not exist"):
        download(wanted, never, unarmed)
    assert not list(unarmed.paths.market.rglob("*.parquet"))  # not even the pre-window units
    source = Source()
    download(units(["bars"], ["iex"], ["AAPL"], [BEFORE]), source, unarmed, report=str)
    assert len(source.calls) == 1
    armed = permit(tmp_path)
    assert download(wanted, source, armed, report=str)["failed"] == 0


def test_smoke_writes_only_under_its_own_directory(tmp_path):
    smoke = authorize(tmp_path, smoke=True).paths
    assert smoke.log == tmp_path / "smoke/shadow/decisions.duckdb"
    real = open_paths(tmp_path, smoke=False)
    assert real.log != smoke.log
    # pointing an evaluation run at the smoke directory is refused too
    with pytest.raises(GateError):
        open_paths(tmp_path / "smoke", smoke=False)


@pytest.mark.parametrize("link", ["directory", "base", "log_symlink", "log_hardlink"])
def test_smoke_cannot_write_into_the_evaluation_log_through_a_link(tmp_path, link):
    real = open_paths(tmp_path, smoke=False)
    real.log.write_bytes(b"evaluation")
    smoke = tmp_path / "smoke"
    if link == "base":
        smoke.symlink_to(tmp_path)
    elif link == "directory":
        smoke.mkdir()
        (smoke / "shadow").symlink_to(real.shadow)
    else:
        (smoke / "shadow").mkdir(parents=True)
        maker = os.symlink if link == "log_symlink" else os.link
        maker(real.log, smoke / "shadow/decisions.duckdb")
    with pytest.raises(GateError):
        authorize(tmp_path, smoke=True)
    assert real.log.read_bytes() == b"evaluation"


def run_cli(monkeypatch, tmp_path, *args):
    for name, value in FAKE_KEYS.items():
        monkeypatch.setenv(name, value)
    return shadow.main(["--data", str(tmp_path), *args])


@pytest.mark.parametrize(
    "args,message",
    [
        (["run"], "M0 does not exist"),
        (["after-close"], "M0 does not exist"),
        (["download", "--start", "2026-11-17", "--end", "2026-11-17"], "M0 does not exist"),
        (["download", "--start", "2026-11-17", "--end", "2026-11-17", "--smoke"], "smoke"),
        (["smoke", "--smoke", "--date", "2026-11-17"], "pre-window"),
    ],
)
def test_the_commands_refuse_without_m0(monkeypatch, tmp_path, capsys, args, message):
    monkeypatch.setattr(shadow, "AlpacaData", never)
    assert run_cli(monkeypatch, tmp_path, *args) == 2
    error = capsys.readouterr().err
    assert message in error and "sk-or-fake" not in error and "fake-secret" not in error
    assert not list(tmp_path.rglob("*.duckdb")) and not list(tmp_path.rglob("*.parquet"))


def test_smoke_command_needs_the_flag(tmp_path):
    with pytest.raises(SystemExit):
        shadow.parser().parse_args(["smoke"])


def test_live_keys_or_endpoints_are_refused(monkeypatch):
    for name, value in FAKE_KEYS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("APCA_API_BASE_URL", "https://api.alpaca.markets")
    with pytest.raises(DownloadError, match="paper"):
        AlpacaData()
    monkeypatch.setenv("APCA_API_BASE_URL", "https://paper-api.alpaca.markets")
    monkeypatch.setenv("APCA_API_KEY_ID", "AKLIVE")
    with pytest.raises(DownloadError, match="paper"):
        AlpacaData()


def test_a_run_needs_a_regular_session_that_has_not_closed():
    calendar = [SESSION]
    assert shadow.todays_session(calendar, SESSION.open - timedelta(hours=2)) == SESSION
    for now in (SESSION.close, SESSION.open - timedelta(days=2)):
        with pytest.raises(GateError):
            shadow.todays_session(calendar, now)


def test_the_key_is_checked_before_a_session_without_showing_the_balance(capsys):
    def get(path, key):
        return 200, b'{"data": {"limit_remaining": 0.1234}}'

    shadow.require_budget("k", 0.05, get=get)
    with pytest.raises(GateError) as refused:
        shadow.require_budget("k", 0.33386, get=get)
    assert "0.1234" not in str(refused.value) + capsys.readouterr().out


def test_half_sessions():
    half = parse_calendar([{"date": "2026-12-24", "open": "09:30", "close": "13:00"}])[0]
    assert (half.last_eligible, half.full, len(half.eligible_bars())) == (198, False, 169)
    assert half.flat == datetime.combine(half.day, time(12, 55), ET)
    assert (SESSION.last_eligible, len(SESSION.eligible_bars())) == (378, 349)


# --- the downloader --------------------------------------------------------------------


def quote_row(ts, bid="10.0", ask="10.1"):
    return {"t": ts, "bp": D(bid), "ap": D(ask), "bs": 1, "as": 2}


def test_download_is_idempotent_resumable_and_exact(tmp_path):
    arm = permit(tmp_path)
    paths = arm.paths
    rows = {"quotes": [[quote_row("2026-10-15T14:00:00.000000001Z")],
                       [quote_row("2026-10-15T14:00:00.000000001Z", "11", "11.1")]]}  # fmt: skip
    wanted = units(["quotes"], ["sip"], ["AAPL", "MSFT"], [date(2026, 10, 15)])
    broken = Source(rows, fail={("quotes", "sip", "MSFT")})
    assert download(wanted, broken, arm, report=str) == {
        "downloaded": 1, "skipped": 0, "failed": 1,
    }  # fmt: skip
    assert not wanted[1].done(paths) and not wanted[1].path(paths).exists()
    again = Source(rows)
    counts = download(wanted, again, arm, report=str)
    assert (counts["downloaded"], counts["skipped"], len(again.calls)) == (1, 1, 1)
    stored = store.read_columns(wanted[0].path(paths), "ts_ns, epoch_us(ts), seq, bid", order="seq")
    ns = store.parse_ns("2026-10-15T14:00:00.000000001Z")
    assert stored == [(ns, ns // 1000 + 1, 0, "10.0"), (ns, ns // 1000 + 1, 1, "11")]
    assert again.calls[0][1]["feed"] == "sip"


def test_downloaded_prices_are_text_columns(tmp_path):
    arm = permit(tmp_path)
    bar = {"t": "2026-10-15T13:30:00Z", "o": 1, "h": 2, "l": 1, "c": D("2.50"), "v": 5,
           "vw": D("1.5")}  # fmt: skip
    unit = Unit("bars", "iex", "AAPL", date(2026, 10, 15))
    download([unit], Source({"bars": [[bar]]}), arm, report=str)
    assert store.read_columns(unit.path(arm.paths), "close, typeof(close)") == [("2.50", "VARCHAR")]


def test_pre_window_news_updated_inside_the_window_is_left_out(tmp_path):
    arm = permit(tmp_path)
    item = {"id": 1, "headline": "h", "created_at": "2026-11-16T10:00:00Z",
            "updated_at": "2026-11-16T10:00:00Z"}  # fmt: skip
    late = item | {"id": 2, "updated_at": "2026-11-17T10:00:00Z"}
    unit = Unit("news", "", "AAPL", BEFORE)
    download([unit], Source({"news": [[item, late]]}), arm, report=str)
    assert store.read_columns(unit.path(arm.paths), "news_id") == [("1",)]


def test_a_malformed_record_leaves_no_file(tmp_path):
    arm = permit(tmp_path)
    unit = Unit("quotes", "iex", "AAPL", date(2026, 10, 15))
    counts = download([unit], Source({"quotes": [[{"t": "bad"}]]}), arm, report=str)
    assert counts["failed"] == 1 and not unit.path(arm.paths).exists()


def test_parse_ns():
    base = store.parse_ns("2026-10-15T14:00:00Z")
    assert store.parse_ns("2026-10-15T14:00:00.5Z") - base == 500_000_000
    assert store.parse_ns("2026-10-15T10:00:00.123456789-04:00") - base == 123_456_789
    with pytest.raises(ValueError):
        store.parse_ns("2026-10-15")


# --- after the close ---------------------------------------------------------------------


def quotes_for(session, skip=0, bid="10.0"):
    """One fresh quote at each eligible tau except the first `skip`, and one at the flat."""
    times = [session.tau(i) for i in session.eligible_bars()][skip:] + [session.flat]
    return [quote_row(t.isoformat(), bid, str(D(bid) + D("0.1"))) for t in times]


def sessions(n):
    days = [DAY + timedelta(days=k) for k in range(n)]
    return parse_calendar(
        [{"date": d.isoformat(), "open": "09:30", "close": "16:00"} for d in days]
    )


def test_after_close_reports_coverage_counts_only(tmp_path):
    arm = permit(tmp_path)
    paths = arm.paths
    log = ShadowLog(arm)
    day = SESSION.day.isoformat()
    log.add("snapshots", *[
        {"run_id": "r", "session": day, "symbol": symbol, "i": i, "tau": SESSION.tau(i),
         "decidable": True, "support": True}
        for symbol in ("AAPL", "MSFT") for i in SESSION.eligible_bars()
    ])  # fmt: skip
    log.add("snapshot_commits", *[
        {"run_id": "r", "session": day, "i": i, "committed_at": SESSION.kappa(i)}
        for i in SESSION.eligible_bars()
    ])  # fmt: skip
    source = Source({"quotes": [quotes_for(SESSION, bid="123.456")]})
    symbols = ("AAPL", "MSFT")
    now = SESSION.close + timedelta(minutes=20)
    (summary,) = after_close(arm, SESSION, [SESSION], source, log, now, symbols=symbols, report=str)
    assert summary["sample_day"] and summary["download_complete"]
    assert summary["execution_coverage"]["AAPL"]["fresh_tau"] == 349
    assert summary["cases"] == {"records": 698, "decidable": 698, "support": 698, "outage": 0}
    assert {c[1]["feed"] for c in source.calls} == {"sip", "iex"}
    assert len(source.calls) == len(session_units(SESSION, symbols)) == 6
    text = (paths.shadow / "coverage" / f"{day}.json").read_text()
    assert "123.4" not in text and "pnl" not in text.lower()
    with pytest.raises(GateError, match="15 minutes"):
        after_close(arm, SESSION, [], source, log, SESSION.close, symbols=symbols)


@pytest.mark.parametrize("skip,ok", [(17, True), (18, False)])  # 95% of 349 is 331.55
def test_execution_coverage_threshold_and_support(tmp_path, skip, ok):
    arm = permit(tmp_path)
    log = ShadowLog(arm)
    source = Source({"quotes": [quotes_for(SESSION, skip=skip)]})
    (summary,) = after_close(
        arm, SESSION, [], source, log, SESSION.close + timedelta(hours=1),
        symbols=("AAPL",), report=str,
    )  # fmt: skip
    assert summary["execution_ok"] is ok
    assert summary["support_ok"] is False and summary["sample_day"] is False  # no snapshots


def test_an_incomplete_session_is_retried_after_each_of_the_next_five(tmp_path):
    arm = permit(tmp_path)
    log = ShadowLog(arm)
    calendar = sessions(7)
    broken = Source(fail={("quotes", "sip", "AAPL")})
    first = calendar[0].day.isoformat()

    def run(session):
        now = session.close + timedelta(hours=1)
        results = after_close(
            arm, session, calendar, broken, log, now, symbols=("AAPL",), report=str
        )
        return {r["session"]: r for r in results}

    run(calendar[0])
    for n, session in enumerate(calendar[1:6], start=1):
        summary = run(session)[first]
        assert len(summary["retried_after"]) == n
        assert summary["resolved"] is (n == 5)
        assert first not in run(session)  # one retry per later session, however often it runs
    assert first not in run(calendar[6])


def test_the_after_close_job_never_runs_without_m0(tmp_path):
    arm = authorize(tmp_path, smoke=False)
    with pytest.raises(GateError):
        after_close(
            arm, SESSION, [], never, ShadowLog(arm), SESSION.close + timedelta(hours=1),
            symbols=("AAPL",),
        )  # fmt: skip
    assert not list(arm.paths.market.rglob("*.parquet"))


# --- the sealed completion log (C8.5) -----------------------------------------------------


def sealed_world(tmp_path, committed=True):
    arm = permit(tmp_path)
    log = ShadowLog(arm)
    day = SESSION.day.isoformat()
    bars = list(SESSION.eligible_bars())
    log.add("snapshots", *[
        {"run_id": "r", "session": day, "symbol": "AAPL", "i": i, "tau": SESSION.tau(i),
         "decidable": True, "support": True}
        for i in bars
    ])  # fmt: skip
    if committed:
        add_entries(log, bars)
    source = Source({"quotes": [quotes_for(SESSION)]})
    return arm, log, source


def add_entries(log, bars):
    day = SESSION.day.isoformat()
    log.add("snapshot_commits", *[
        {"run_id": "r", "session": day, "i": i, "committed_at": SESSION.kappa(i)} for i in bars
    ])  # fmt: skip


def close_out(arm, log, source, session=SESSION):
    results = after_close(
        arm, session, [SESSION, session], source, log, session.close + timedelta(hours=1),
        symbols=("AAPL",), report=str,
    )  # fmt: skip
    return {r["session"]: r for r in results}[SESSION.day.isoformat()]


def evaluate(arm, log):
    return case_status(log, SESSION.day, sealed_completions(arm.paths, SESSION.day))


def test_an_entry_written_after_the_seal_is_ignored(tmp_path):
    arm, log, source = sealed_world(tmp_path, committed=False)
    add_entries(log, [30])
    first = close_out(arm, log, source)
    assert first["seal_ok"] and first["cases"]["outage"] == 348
    add_entries(log, list(SESSION.eligible_bars())[1:])  # late: after the seal
    assert sum(c["outage"] for c in evaluate(arm, log)) == 348
    again = close_out(arm, log, source)  # running the job again does not re-seal
    assert again["completion_log_sha256"] == first["completion_log_sha256"]
    assert again["cases"]["outage"] == 348 and again["sample_day"] is False


def test_the_log_is_sealed_and_recorded_before_anything_is_downloaded(tmp_path):
    arm, log, _ = sealed_world(tmp_path)
    seen = []

    class Watching(Source):
        def pages(self, kind, params):
            record = json.loads(summary_path(arm.paths, SESSION.day).read_text())
            seen.append(record["completion_log_sha256"])
            seen.append(seal_path(arm.paths, SESSION.day).is_file())
            return super().pages(kind, params)

    summary = close_out(arm, log, Watching({"quotes": [quotes_for(SESSION)]}))
    assert seen[:2] == [summary["completion_log_sha256"], True]
    assert summary["sample_day"]


@pytest.mark.parametrize("damage", ["edit", "delete", "truncate"])
def test_a_seal_that_does_not_match_excludes_the_session(tmp_path, damage):
    arm, log, source = sealed_world(tmp_path)
    assert close_out(arm, log, source)["sample_day"]
    path = seal_path(arm.paths, SESSION.day)
    if damage == "delete":
        path.unlink()
    else:
        raw = path.read_bytes()
        path.write_bytes(raw[:-5] if damage == "truncate" else raw.replace(b'"r"', b'"s"'))
    with pytest.raises(SealError):
        evaluate(arm, log)
    later = sessions(7)
    for n, session in enumerate(later[1:6], start=1):
        summary = close_out(arm, log, source, session)
        assert (summary["seal_ok"], summary["sample_day"]) == (False, False)
        assert summary["resolved"] is (n == 5)


def test_a_log_that_cannot_be_sealed_gets_no_execution_download(tmp_path):
    arm, log, _ = sealed_world(tmp_path)
    (arm.paths.shadow / "seals").write_text("in the way")
    summary = close_out(arm, log, never_source())
    assert summary["completion_log_sha256"] is None
    assert (summary["seal_ok"], summary["download_complete"], summary["sample_day"]) == (
        False, False, False,
    )  # fmt: skip
    (arm.paths.shadow / "seals").unlink()  # a later retry can seal it
    assert close_out(arm, log, Source({"quotes": [quotes_for(SESSION)]}), sessions(2)[1])[
        "sample_day"
    ]


def never_source():
    class Never(Source):
        def pages(self, *_):
            raise AssertionError("downloaded before the log was sealed")

    return Never()


def test_a_log_still_unsealed_after_the_fifth_retry_is_terminally_unsealable(tmp_path):
    arm, log, _ = sealed_world(tmp_path)
    blocker = arm.paths.shadow / "seals"
    blocker.write_text("in the way")
    later = sessions(8)
    first = close_out(arm, log, never_source())
    assert first["unsealable"] is False
    for n, session in enumerate(later[1:6], start=1):
        summary = close_out(arm, log, never_source(), session)
        assert (len(summary["retried_after"]), summary["unsealable"]) == (n, n == 5)
    path = summary_path(arm.paths, SESSION.day)
    record = json.loads(path.read_text())
    assert record["unsealable"] is True and record["resolved"] is True
    assert record["completion_log_sha256"] is None and record["sample_day"] is False

    blocker.unlink()  # sealing would now work, and must not be tried
    before = path.read_bytes()
    results = after_close(
        arm, later[6], [SESSION, later[6]], Source({"quotes": [quotes_for(later[6])]}), log,
        later[6].close + timedelta(hours=1), symbols=("AAPL",), report=str,
    )  # fmt: skip
    assert [r["session"] for r in results] == [later[6].day.isoformat()]
    again = after_close(  # the job run again for that very day
        arm, SESSION, [SESSION], never_source(), log, SESSION.close + timedelta(days=9),
        symbols=("AAPL",), report=str,
    )  # fmt: skip
    assert again == [record] and path.read_bytes() == before
    assert not seal_path(arm.paths, SESSION.day).exists()
    with pytest.raises(SealError):
        sealed_completions(arm.paths, SESSION.day)


def test_a_sealed_session_is_never_called_unsealable(tmp_path):
    arm, log, _ = sealed_world(tmp_path)
    broken = Source(fail={("quotes", "sip", "AAPL")})  # the download, not the seal, fails
    close_out(arm, log, broken)
    for session in sessions(6)[1:]:
        summary = close_out(arm, log, broken, session)
    assert summary["resolved"] and summary["seal_ok"] and summary["unsealable"] is False
