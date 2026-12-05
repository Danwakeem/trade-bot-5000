"""After the close: execution quotes and final bars, then a coverage summary (plan §1.7).

COUNTS AND COVERAGE ONLY (plan §6.2). Nothing here reads a price to produce a number
other than "was there a fresh quote"; there is no P&L, return or statistic.

A session whose seal or download is incomplete is retried once after each of the next 5
sessions (plan §7.6, rule 3). A seal still missing after the fifth retry is recorded as
"unsealable": terminal, excluded, and never tried again. "No seal" includes one whose hash
was recorded but can no longer be read before the download ever completed.
"""

import hashlib
import json
import os
from collections import Counter
from datetime import UTC, date, datetime, timedelta

import numpy as np

from tradebot import store, strictjson
from tradebot.alpaca_data import Session
from tradebot.download import Unit, download, units
from tradebot.features import FRESH_NS
from tradebot.gate import GateError, Paths, Permit
from tradebot.news import SYMBOLS
from tradebot.shadowlog import ShadowLog
from tradebot.simulator import commit_outage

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


# --- the sealed completion log and the outage rule (plan v1.1 C8.5) ----------------------
#
# A session's completion entries are sealed ONCE, after its close and before its execution
# data is downloaded, and the file's hash goes into the coverage record. Every later read
# (readiness evaluations, the run) uses only that sealed file: `sealed_completions`.
# Entries added to the log afterwards are ignored.

RECORD_BY = timedelta(milliseconds=1500)  # sigma - tau


class SealError(Exception):
    """The completion log cannot be sealed, or does not match its recorded hash."""


def seal_path(paths: Paths, day: date):
    return paths.shadow / "seals" / f"{day.isoformat()}.completions.json"


def completion_entries(log: ShadowLog, day: date) -> list[list]:
    """What the log holds now. Only for making a seal; evaluations read the seal."""
    rows = log.rows(
        "SELECT run_id, i, committed_at FROM snapshot_commits WHERE session = ? "
        "ORDER BY run_id, i, committed_at",
        [day.isoformat()],
    )
    return [
        [r["run_id"], r["i"], r["committed_at"] and r["committed_at"].isoformat()] for r in rows
    ]


def _parse_seal(raw: bytes, day: date) -> list[list]:
    """The entries of a seal file, or SealError if it is not completely readable."""
    try:
        content = strictjson.loads(raw)
        entries = content["entries"]
        shaped = isinstance(entries, list) and all(
            isinstance(e, list)
            and len(e) == 3
            and isinstance(e[0], str)
            and type(e[1]) is int
            and (e[2] is None or isinstance(e[2], str))
            for e in entries
        )
        if set(content) != {"session", "entries"} or content["session"] != day.isoformat():
            raise SealError(f"the sealed log of {day} is not for that session")
        if not shaped:
            raise SealError(f"the sealed log of {day} is malformed")
        return entries
    except SealError:
        raise
    except Exception as error:
        raise SealError(f"the sealed log of {day} is unreadable: {type(error).__name__}") from None


def seal_completions(permit: Permit, log: ShadowLog, day: date) -> str:
    """Write the seal file if there is none (never replace one), read it back and return
    its hash. A file that cannot be fully read is a failed seal."""
    permit.require_days([day])
    path = seal_path(permit.paths, day)
    try:
        if not os.path.lexists(path):
            content = {"session": day.isoformat(), "entries": completion_entries(log, day)}
            store.write_once(permit, path, json.dumps(content, separators=(",", ":")).encode())
        raw = path.read_bytes()
    except Exception as error:
        raise SealError(f"cannot seal {day}: {type(error).__name__}") from None
    _parse_seal(raw, day)
    return hashlib.sha256(raw).hexdigest()


def sealed_completions(paths: Paths, day: date) -> list[list]:
    """The entries of the sealed log named by the coverage record, or SealError."""
    try:
        record = strictjson.loads(summary_path(paths, day).read_bytes(), strictjson.COVERAGE)
        if record.get("unsealable"):
            raise SealError(f"{day} is unsealable (terminal)")
        wanted = record["completion_log_sha256"]
        raw = seal_path(paths, day).read_bytes()
    except SealError:
        raise
    except Exception as error:
        raise SealError(f"no readable sealed log for {day}: {type(error).__name__}") from None
    return verify_seal(raw, wanted, day)


def verify_seal(raw: bytes, wanted: str, day: date) -> list[list]:
    """The entries of these seal bytes, or SealError unless they hash to `wanted` and are
    completely readable."""
    if hashlib.sha256(raw).hexdigest() != wanted:
        raise SealError(f"the sealed log of {day} does not match its hash")
    return _parse_seal(raw, day)


def _seal_matches(paths: Paths, day: date) -> bool:
    try:
        sealed_completions(paths, day)
    except SealError:
        return False
    return True


def _stamp_ns(text) -> int | None:
    """A sealed commit-return stamp (naive UTC) as nanoseconds, or None if unreadable."""
    try:
        return store.to_ns(datetime.fromisoformat(text).replace(tzinfo=UTC))
    except (TypeError, ValueError):
        return None


def _cases(log: ShadowLog, day: date, entries: list[list]) -> dict[tuple, dict]:
    stamps: dict[tuple, list[int]] = {}
    for run_id, i, text in entries:
        if (ns := _stamp_ns(text)) is not None:
            stamps.setdefault((run_id, i), []).append(ns)
    cases: dict[tuple, dict] = {}
    for row in log.rows(
        "SELECT run_id, symbol, i, tau, decidable, support FROM snapshots WHERE session = ? "
        "ORDER BY tau, run_id",
        [day.isoformat()],
    ):
        case = cases.setdefault(
            (row["symbol"], row["i"]),
            {"decidable": False, "support": False, "outage": True, "written_at": None},
        )
        sigma = store.to_ns(row["tau"].replace(tzinfo=UTC) + RECORD_BY)
        written = min(stamps.get((row["run_id"], row["i"]), ()), default=None)
        outage = commit_outage(written, sigma)  # the simulator's own rule
        case["decidable"] |= bool(row["decidable"])
        case["support"] |= bool(row["support"]) and not outage
        if written is not None and (case["written_at"] is None or written < case["written_at"]):
            case["written_at"] = written
        case["outage"] &= outage
    return cases


def case_status(log: ShadowLog, day: date, entries: list[list]) -> list[dict]:
    """One row per (symbol, i). A case is an outage unless `entries` hold a readable
    commit-return stamp before sigma for its record."""
    return [
        {"symbol": s, "i": i} | {k: c[k] for k in ("decidable", "support", "outage")}
        for (s, i), c in sorted(_cases(log, day, entries).items())
    ]


def sealed_written_at(log: ShadowLog, paths: Paths, day: date) -> dict[tuple, int | None]:
    """`simulator.Case.written_at` for each (symbol, i) with a snapshot record: the stamp
    from the SEALED log only, in epoch nanoseconds, or None. Raises SealError if the
    session has no seal that matches its hash."""
    entries = sealed_completions(paths, day)
    return {key: case["written_at"] for key, case in _cases(log, day, entries).items()}


def log_counts(log: ShadowLog, session: Session, entries: list[list]) -> dict:
    day = [session.day.isoformat()]

    def counts(sql: str) -> dict:
        return {" ".join(str(v) for v in list(r.values())[:-1]): r["n"] for r in log.rows(sql, day)}

    status = case_status(log, session.day, entries)
    cases = {"records": len(status)}
    cases |= {k: sum(c[k] for c in status) for k in ("decidable", "support", "outage")}
    return {
        "cases": cases,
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
    paths: Paths,
    session: Session,
    exec_feed: str,
    log: ShadowLog,
    entries: list[list] | None,
    symbols=SYMBOLS,
) -> dict:
    """`entries` is the sealed log; None (unsealed or mismatched) excludes the session."""
    coverage = execution_coverage(paths, session, exec_feed, symbols)
    counts = log_counts(log, session, entries or [])
    eligible_cases = len(symbols) * len(session.eligible_bars())
    execution_ok = all(c["passes"] for c in coverage.values())
    support_ok = counts["cases"]["support"] * 2 >= eligible_cases
    summary = {
        "session": session.day.isoformat(),
        "exec_feed": exec_feed,
        "download_complete": all(u.done(paths) for u in session_units(session, symbols)),
        "seal_ok": entries is not None,
        "eligible_cases": eligible_cases,
        "execution_coverage": coverage,
        "execution_ok": execution_ok,
        "support_ok": support_ok,
        "sample_day": False,  # set below: every condition must hold
        **counts,
    }
    # Not decided as included before its download has resolved (§7.6).
    summary["sample_day"] = (
        summary["seal_ok"] and summary["download_complete"] and execution_ok and support_ok
    )
    return summary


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
        old = strictjson.loads(path.read_bytes(), strictjson.COVERAGE)
        retried = old.get("retried_after", [])
        if old.get("unsealable"):
            continue  # terminal
        done = old.get("download_complete") and old.get("seal_ok")
        if done:  # and the seal must still match
            done = _seal_matches(paths, earlier.day)
        if not done and len(retried) < MAX_RETRIES and session.day.isoformat() not in retried:
            todo.append((earlier, True))
    results = []
    for target, is_retry in todo:
        path = summary_path(paths, target.day)
        record = {}
        if path.is_file():
            record = strictjson.loads(path.read_bytes(), strictjson.COVERAGE)
        if record.get("unsealable"):  # run again for that day: nothing is retried
            results.append(record)
            continue
        retried = record.get("retried_after", [])
        if is_retry:
            retried.append(session.day.isoformat())
        sha = record.get("completion_log_sha256")
        entries = None
        try:
            if sha is None:  # sealed once; recorded BEFORE anything is downloaded
                sha = seal_completions(permit, log, target.day)
                record |= {"session": target.day.isoformat(), "completion_log_sha256": sha}
                store.write_json(permit, path, record | {"retried_after": retried})
            entries = sealed_completions(paths, target.day)
        except SealError as error:
            report(str(error))
        tally: Counter = Counter()
        if entries is not None:  # no execution data without a seal that was just read
            wanted = session_units(target, symbols)
            tally.update(download(wanted, source, permit, report=report))
        summary = summarize(paths, target, exec_feed, log, entries, symbols)
        summary["completion_log_sha256"] = sha
        summary["retried_after"] = retried
        done = summary["download_complete"] and summary["seal_ok"]
        summary["resolved"] = done or len(retried) >= MAX_RETRIES
        # A session that once had both its seal and its full download is "completed"; a
        # seal that goes bad AFTER that is the readiness and run checks' matter (§7.6).
        summary["completed"] = bool(record.get("completed")) or done
        # Terminal (§1.7): no usable seal, never completed, and no retries left.
        summary["unsealable"] = (
            entries is None and not summary["completed"] and len(retried) >= MAX_RETRIES
        )
        summary["download_units"] = dict(tally)
        store.write_json(permit, path, summary)
        results.append(summary)
    return results
