"""No window data or shadow snapshot without M0; smoke never reaches evaluation data."""

import os
from datetime import date, datetime, time, timedelta

import pytest
from plan_helpers import DAY, SESSION, m0_body, write_m0

from tradebot import shadow, store
from tradebot.afterclose import after_close, session_units
from tradebot.alpaca_data import AlpacaData, DownloadError, parse_calendar
from tradebot.download import Unit, download, units
from tradebot.gate import GateError, load_m0, open_paths
from tradebot.market import ET, read_parquet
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
    paths = open_paths(tmp_path, smoke=False)
    wanted = units(["bars", "quotes", "news"], ["iex", "sip"], ["AAPL"], [BEFORE, WINDOW])
    with pytest.raises(GateError, match="M0 does not exist"):
        download(wanted, never, paths)
    assert not list(paths.market.rglob("*.parquet"))  # not even the pre-window units
    source = Source()
    download(units(["bars"], ["iex"], ["AAPL"], [BEFORE]), source, paths, report=str)
    assert len(source.calls) == 1
    write_m0(tmp_path)
    assert download(wanted, source, paths, report=str)["failed"] == 0


@pytest.mark.parametrize(
    "change,what",
    [
        (lambda b: b.update(exec_feed="otc"), "exec_feed"),
        (lambda b: b.update(panel=b["panel"][:3]), "panel"),
        (lambda b: b.update(news_entitlement="maybe"), "news_entitlement"),
        (lambda b: b.update(thresholds={}), "thresholds"),
        (lambda b: b.update(plan_commit="abc"), "plan_commit"),
        (lambda b: b["models"]["liquid/d1.2"].update(identity=None), "identity"),
        (lambda b: b.pop("b4_no_news"), "unreadable"),
    ],
)
def test_an_incomplete_m0_is_refused(tmp_path, change, what):
    body = m0_body()
    change(body)
    write_m0(tmp_path, body)
    with pytest.raises(GateError, match=what):
        load_m0(tmp_path)


def test_a_tampered_m0_is_refused(tmp_path):
    write_m0(tmp_path, digest="0" * 64)
    with pytest.raises(GateError, match="hash"):
        load_m0(tmp_path)
    (tmp_path / "manifest/M0.json").write_text("{")
    with pytest.raises(GateError):
        load_m0(tmp_path)


def test_smoke_never_downloads_window_data_even_with_m0(tmp_path):
    write_m0(tmp_path)
    paths = open_paths(tmp_path, smoke=True)
    with pytest.raises(GateError, match="smoke"):
        download(units(["bars"], ["iex"], ["AAPL"], [WINDOW]), never, paths)


def test_smoke_writes_only_under_its_own_directory(tmp_path):
    smoke = open_paths(tmp_path, smoke=True)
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
        open_paths(tmp_path, smoke=True)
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


def quote_row(ts, bid=10.0, ask=10.1):
    return {"t": ts, "bp": bid, "ap": ask, "bs": 1, "as": 2}


def test_download_is_idempotent_resumable_and_exact(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    rows = {"quotes": [[quote_row("2026-10-15T14:00:00.000000001Z")],
                       [quote_row("2026-10-15T14:00:00.000000001Z", 11, 11.1)]]}  # fmt: skip
    wanted = units(["quotes"], ["sip"], ["AAPL", "MSFT"], [date(2026, 10, 15)])
    broken = Source(rows, fail={("quotes", "sip", "MSFT")})
    assert download(wanted, broken, paths, report=str) == {
        "downloaded": 1, "skipped": 0, "failed": 1,
    }  # fmt: skip
    assert not wanted[1].done(paths) and not wanted[1].path(paths).exists()
    again = Source(rows)
    counts = download(wanted, again, paths, report=str)
    assert (counts["downloaded"], counts["skipped"], len(again.calls)) == (1, 1, 1)
    stored = store.read_columns(wanted[0].path(paths), "ts_ns, epoch_us(ts), seq, bid", order="seq")
    ns = store.parse_ns("2026-10-15T14:00:00.000000001Z")
    assert stored == [(ns, ns // 1000 + 1, 0, 10.0), (ns, ns // 1000 + 1, 1, 11.0)]
    assert again.calls[0][1]["feed"] == "sip"


def test_downloaded_bars_load_with_the_harness_schema(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    bar = {"t": "2026-10-15T13:30:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 5, "vw": 1.5}
    unit = Unit("bars", "iex", "AAPL", date(2026, 10, 15))
    download([unit], Source({"bars": [[bar]]}), paths, report=str)
    folder = tmp_path / "view"
    folder.mkdir()
    (folder / "bars.parquet").write_bytes(unit.path(paths).read_bytes())
    assert read_parquet(folder, "bars")[0].close == 2


def test_pre_window_news_updated_inside_the_window_is_left_out(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    item = {"id": 1, "headline": "h", "created_at": "2026-11-16T10:00:00Z",
            "updated_at": "2026-11-16T10:00:00Z"}  # fmt: skip
    late = item | {"id": 2, "updated_at": "2026-11-17T10:00:00Z"}
    unit = Unit("news", "", "AAPL", BEFORE)
    download([unit], Source({"news": [[item, late]]}), paths, report=str)
    assert store.read_columns(unit.path(paths), "news_id") == [("1",)]


def test_a_malformed_record_leaves_no_file(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    unit = Unit("quotes", "iex", "AAPL", date(2026, 10, 15))
    counts = download([unit], Source({"quotes": [[{"t": "bad"}]]}), paths, report=str)
    assert counts["failed"] == 1 and not unit.path(paths).exists()


def test_parse_ns():
    base = store.parse_ns("2026-10-15T14:00:00Z")
    assert store.parse_ns("2026-10-15T14:00:00.5Z") - base == 500_000_000
    assert store.parse_ns("2026-10-15T10:00:00.123456789-04:00") - base == 123_456_789
    with pytest.raises(ValueError):
        store.parse_ns("2026-10-15")


# --- after the close ---------------------------------------------------------------------


def quotes_for(session, skip=0, bid=10.0):
    """One fresh quote at each eligible tau except the first `skip`, and one at the flat."""
    times = [session.tau(i) for i in session.eligible_bars()][skip:] + [session.flat]
    return [quote_row(t.isoformat(), bid, bid + 0.1) for t in times]


def sessions(n):
    days = [DAY + timedelta(days=k) for k in range(n)]
    return parse_calendar(
        [{"date": d.isoformat(), "open": "09:30", "close": "16:00"} for d in days]
    )


def test_after_close_reports_coverage_counts_only(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    write_m0(tmp_path)
    log = ShadowLog(paths.log)
    day = SESSION.day.isoformat()
    log.add("snapshots", *[
        {"run_id": "r", "session": day, "symbol": s, "i": i, "decidable": True, "support": True}
        for s in ("AAPL", "MSFT") for i in SESSION.eligible_bars()
    ])  # fmt: skip
    source = Source({"quotes": [quotes_for(SESSION, bid=123.456)]})
    symbols = ("AAPL", "MSFT")
    now = SESSION.close + timedelta(minutes=20)
    (summary,) = after_close(
        paths, SESSION, [SESSION], "sip", source, log, now, symbols=symbols, report=str
    )
    assert summary["sample_day"] and summary["download_complete"]
    assert summary["execution_coverage"]["AAPL"]["fresh_tau"] == 349
    assert summary["cases"] == {"records": 698, "decidable": 698, "support": 698}
    assert {c[1]["feed"] for c in source.calls} == {"sip", "iex"}
    assert len(source.calls) == len(session_units(SESSION, symbols)) == 6
    text = (paths.shadow / "coverage" / f"{day}.json").read_text()
    assert "123.4" not in text and "pnl" not in text.lower()
    with pytest.raises(GateError, match="15 minutes"):
        after_close(paths, SESSION, [], "sip", source, log, SESSION.close, symbols=symbols)


@pytest.mark.parametrize("skip,ok", [(17, True), (18, False)])  # 95% of 349 is 331.55
def test_execution_coverage_threshold_and_support(tmp_path, skip, ok):
    paths = open_paths(tmp_path, smoke=False)
    write_m0(tmp_path)
    log = ShadowLog(paths.log)
    source = Source({"quotes": [quotes_for(SESSION, skip=skip)]})
    (summary,) = after_close(
        paths, SESSION, [], "sip", source, log, SESSION.close + timedelta(hours=1),
        symbols=("AAPL",), report=str,
    )  # fmt: skip
    assert summary["execution_ok"] is ok
    assert summary["support_ok"] is False and summary["sample_day"] is False  # no snapshots


def test_an_incomplete_session_is_retried_after_each_of_the_next_five(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    write_m0(tmp_path)
    log = ShadowLog(paths.log)
    calendar = sessions(7)
    broken = Source(fail={("quotes", "sip", "AAPL")})
    first = calendar[0].day.isoformat()

    def run(session):
        now = session.close + timedelta(hours=1)
        results = after_close(
            paths, session, calendar, "sip", broken, log, now, symbols=("AAPL",), report=str
        )
        return {r["session"]: r for r in results}

    run(calendar[0])
    for n, session in enumerate(calendar[1:6], start=1):
        summary = run(session)[first]
        assert len(summary["retried_after"]) == n
        assert summary["resolved"] is (n == 5)
        assert first not in run(session)  # one retry per later session, however often it runs
    assert first not in run(calendar[6])


def test_the_after_close_job_never_gets_window_data_without_m0(tmp_path):
    paths = open_paths(tmp_path, smoke=False)
    with pytest.raises(GateError):
        after_close(
            paths, SESSION, [], "sip", never, ShadowLog(paths.log),
            SESSION.close + timedelta(hours=1), symbols=("AAPL",),
        )  # fmt: skip
    assert not list(paths.market.rglob("*.parquet"))
