"""After the close: execution quotes and final bars, then a coverage summary (plan §1.7).

COUNTS AND COVERAGE ONLY (plan §6.2). Nothing here reads a price to produce a number
other than "was there a fresh quote"; there is no P&L, return or statistic.

A session whose download is incomplete is retried once after each of the next 5 sessions
(plan §7.6, rule 3).
"""

import json
from collections import Counter
from datetime import date, datetime, timedelta

import numpy as np

from tradebot import store
from tradebot.alpaca_data import Session
from tradebot.download import Unit, download, units
from tradebot.features import FRESH_NS
from tradebot.gate import GateError, Paths, Permit
from tradebot.news import SYMBOLS
from tradebot.shadowlog import ShadowLog

SIP_DELAY = timedelta(minutes=16)  # the free plan withholds the latest 15 minutes of SIP
MAX_RETRIES = 5
_VALID = "valid"  # decided exactly, in Decimal, when the quote was written


def _fresh(times: np.ndarray, instant_ns: int) -> bool:
    n = int(np.searchsorted(times, instant_ns, side="right"))
    return n > 0 and instant_ns - int(times[n - 1]) <= FRESH_NS


def session_units(session: Session, symbols=SYMBOLS) -> list[Unit]:
    """SIP and IEX execution quotes, and the final IEX bars."""
    day = [session.day]
    return units(["quotes"], ["sip", "iex"], symbols, day) + units(["bars"], ["iex"], symbols, day)


def execution_coverage(paths: Paths, session: Session, feed: str, symbols=SYMBOLS) -> dict:
    """Per symbol: downloaded, share of eligible tau with a fresh q_X, q_X(F) fresh."""
    out = {}
    for symbol in symbols:
        unit = Unit("quotes", feed, symbol, session.day)
        if not unit.done(paths):
            out[symbol] = {"complete": False, "passes": False}
            continue
        times = store.read_array(unit.path(paths), "ts_ns", where=_VALID)
        eligible = [store.to_ns(session.tau(i)) for i in session.eligible_bars()]
        fresh = sum(_fresh(times, t) for t in eligible)
        flat = _fresh(times, store.to_ns(session.flat))
        out[symbol] = {
            "complete": True,
            "quotes": len(times),
            "eligible_tau": len(eligible),
            "fresh_tau": fresh,
            "fresh_at_flat": flat,
            "passes": fresh * 100 >= 95 * len(eligible) and flat,
        }
    return out


def log_counts(log: ShadowLog, session: Session) -> dict:
    day = [session.day.isoformat()]

    def counts(sql: str) -> dict:
        return {" ".join(str(v) for v in list(r.values())[:-1]): r["n"] for r in log.rows(sql, day)}

    cases = log.rows(
        "SELECT count(*) AS records, coalesce(sum(decidable::INT), 0) AS decidable, "
        "coalesce(sum(support::INT), 0) AS support FROM "
        "(SELECT symbol, i, bool_or(decidable) AS decidable, bool_or(support) AS support "
        "FROM snapshots WHERE session = ? AND written_at IS NOT NULL GROUP BY symbol, i)",
        day,
    )[0]
    return {
        "cases": {k: int(v) for k, v in cases.items()},
        "calls": counts(
            "SELECT model, kind, class, coalesce(reason, 'used'), count(*) AS n FROM calls "
            "WHERE session = ? GROUP BY ALL ORDER BY ALL"
        ),
        "served": counts(
            "SELECT model, served_model, provider, count(*) AS n FROM calls WHERE session = ? "
            "AND served_model IS NOT NULL GROUP BY ALL ORDER BY ALL"
        ),
        "judgments": counts(
            "SELECT model, symbol, count(*) AS n FROM judgments WHERE session = ? "
            "GROUP BY ALL ORDER BY ALL"
        ),
        "events": counts(
            "SELECT event, count(*) AS n FROM events WHERE session = ? GROUP BY ALL ORDER BY ALL"
        ),
    }


def summarize(
    paths: Paths, session: Session, exec_feed: str, log: ShadowLog, symbols=SYMBOLS
) -> dict:
    coverage = execution_coverage(paths, session, exec_feed, symbols)
    counts = log_counts(log, session)
    eligible_cases = len(symbols) * len(session.eligible_bars())
    execution_ok = all(c["passes"] for c in coverage.values())
    support_ok = counts["cases"]["support"] * 2 >= eligible_cases
    return {
        "session": session.day.isoformat(),
        "exec_feed": exec_feed,
        "download_complete": all(u.done(paths) for u in session_units(session, symbols)),
        "eligible_cases": eligible_cases,
        "execution_coverage": coverage,
        "execution_ok": execution_ok,
        "support_ok": support_ok,
        "sample_day": execution_ok and support_ok,
        **counts,
    }


def summary_path(paths: Paths, day: date):
    return paths.shadow / "coverage" / f"{day.isoformat()}.json"


def after_close(
    permit: Permit,
    session: Session,
    sessions: list[Session],
    source,
    log: ShadowLog,
    now: datetime,
    symbols=SYMBOLS,
    report=print,
) -> list[dict]:
    """Process `session`, then retry earlier incomplete ones. `sessions` is the calendar."""
    exec_feed = permit.require_m0().exec_feed  # the after-close job is evaluation work
    paths = permit.paths
    if now < session.close + SIP_DELAY:
        raise GateError("too early: SIP history lags by 15 minutes after the close")
    todo = [(session, False)]
    for earlier in sessions:
        path = summary_path(paths, earlier.day)
        if earlier.day >= session.day or not path.is_file():
            continue
        old = json.loads(path.read_text())
        retried = old.get("retried_after", [])
        if (
            not old["download_complete"]
            and len(retried) < MAX_RETRIES
            and session.day.isoformat() not in retried
        ):
            todo.append((earlier, True))
    results = []
    for target, is_retry in todo:
        path = summary_path(paths, target.day)
        retried = json.loads(path.read_text()).get("retried_after", []) if path.is_file() else []
        if is_retry:
            retried.append(session.day.isoformat())
        tally: Counter = Counter()
        tally.update(download(session_units(target, symbols), source, permit, report=report))
        summary = summarize(paths, target, exec_feed, log, symbols)
        summary["retried_after"] = retried
        summary["resolved"] = summary["download_complete"] or len(retried) >= MAX_RETRIES
        summary["download_units"] = dict(tally)
        store.write_json(permit, path, summary)
        results.append(summary)
    return results
