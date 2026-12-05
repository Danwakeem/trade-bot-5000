"""A sealed shadow session as simulator inputs (plan §1.7, §4.1, C5, C8.5).

Outage status comes ONLY from the sealed completion log, read by the hash in the session's
coverage record. The snapshot records, calls and judgments come from the shadow log, which
is opened as a private copy (`dashboard.snapshot`), never in place.

Prices are parsed from their stored decimal text into `Decimal`; sizes are not needed.
Nothing here prints or writes.
"""

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import groupby
from pathlib import Path

import duckdb
import numpy as np

from tradebot import store
from tradebot.afterclose import SealError, sealed_completions, summary_path
from tradebot.decision import PINNED_MODELS
from tradebot.download import Unit
from tradebot.gate import Paths
from tradebot.market import DUCKDB_CONFIG
from tradebot.news import SYMBOLS
from tradebot.sessions import Session
from tradebot.simulator import Answer, Case, commit_outage
from tradebot.strategies import NO_NEWS, WITH_NEWS
from tradebot.support import Tick

# Session statuses. Only `SAMPLE` days count (§1.7); every one is still simulated.
SAMPLE = "sample"
NOT_SAMPLE = "excluded: coverage or support"
UNSEALABLE = "excluded: unsealable"
MISMATCHED = "excluded: sealed log does not match its hash"
UNRESOLVED = "unresolved"


class IntegrityFailure(Exception):
    """At the final run, a sealed log does not match its recorded hash (§7.6): the run
    stops with no result. The message names the session only."""


@dataclass(frozen=True)
class SessionStatus:
    status: str
    resolved: bool  # §7.6 rule 3: evaluations may pass this session
    entries: list | None = field(default=None, repr=False)  # the SEALED completion entries


def session_status(paths: Paths, day: date, final: bool = False) -> SessionStatus:
    """What the coverage record and the sealed log say. With `final`, a mismatch raises."""
    try:
        record = json.loads(summary_path(paths, day).read_text())
        assert isinstance(record, dict)
    except FileNotFoundError:
        return SessionStatus(UNRESOLVED, False)
    except Exception:
        record = {}  # unreadable: below, there is no hash to trust
    if record.get("unsealable") is True:
        return SessionStatus(UNSEALABLE, True)
    resolved = record.get("resolved") is True
    sealed_once = record.get("completion_log_sha256") is not None
    try:
        entries = sealed_completions(paths, day)
    except SealError:
        if sealed_once:
            if final:
                raise IntegrityFailure(f"integrity failure: sealed log of {day}") from None
            # Before the run a mismatch excludes the session (§1.7). One that had already
            # completed is resolved: nothing is left to wait for.
            return SessionStatus(MISMATCHED, resolved or record.get("completed") is True)
        return SessionStatus(UNRESOLVED, False)  # being retried
    if not resolved:
        return SessionStatus(UNRESOLVED, False, entries)
    sample = record.get("sample_day") is True
    return SessionStatus(SAMPLE if sample else NOT_SAMPLE, True, entries)


def _ns(stamp: datetime | None) -> int | None:
    """A shadow-log TIMESTAMP (naive UTC) as epoch nanoseconds."""
    return None if stamp is None else store.to_ns(stamp.replace(tzinfo=UTC))


def _stamps(entries: Sequence[list]) -> dict[tuple[str, int], int]:
    """(run_id, bar) -> the earliest readable commit-return stamp in the sealed log."""
    out: dict[tuple[str, int], int] = {}
    for run_id, i, text in entries:
        try:
            ns = _ns(datetime.fromisoformat(text))
        except (TypeError, ValueError):
            continue
        out[run_id, i] = min(ns, out.get((run_id, i), ns))
    return out


def _rows(db, sql: str, day: date) -> list[dict]:
    cursor = db.execute(sql, [day.isoformat()])
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _cost(usage: str | None) -> float:
    try:
        cost = json.loads(usage)["cost"]
        return float(cost) if cost and 0 < float(cost) < 1 else 0.0
    except (TypeError, ValueError, KeyError):
        return 0.0


@dataclass
class Loaded:
    """One session's simulator inputs, apart from the quotes."""

    cases: list[Case] = field(default_factory=list, repr=False)
    answers: list[Answer] = field(default_factory=list, repr=False)
    features: dict = field(default_factory=dict, repr=False)  # case key -> features
    first_kappa: int | None = None
    # Recorded OpenRouter cost in dollars: model -> {variant: price calls, "headline": ...}.
    cost: dict = field(default_factory=dict, repr=False)


def load_session(db, session: Session, entries: Sequence[list] | None) -> Loaded:
    """`entries` is the sealed completion log; None means every case is an outage."""
    day = session.date
    out = Loaded()
    stamps = _stamps(entries or ())
    snapshots: dict[tuple[int, str], list[dict]] = {}
    for row in _rows(db, "SELECT * FROM snapshots WHERE session = ? ORDER BY tau, run_id", day):
        snapshots.setdefault((row["i"], row["symbol"]), []).append(row)

    chosen: dict[tuple[int, str], tuple[str, dict | None, int | None]] = {}
    for (i, symbol), rows in snapshots.items():
        # One record per case: the first whose commit made it (rule C8.5), else the first.
        def written(row):
            return stamps.get((row["run_id"], row["i"]))

        record = next((r for r in rows if not commit_outage(written(r), session.sigma(i))), rows[0])
        chosen[i, symbol] = (record["run_id"], record, written(record))

    calls = _rows(db, "SELECT * FROM calls WHERE session = ? ORDER BY sent_at, run_id, seq", day)
    news_rows = _rows(db, "SELECT * FROM decisions WHERE session = ? AND variant = 'news'", day)
    # A case whose record never reached the log was still computed and dispatched.
    for call in calls:
        if call["kind"] == "price":
            chosen.setdefault((call["i"], call["symbol"]), (call["run_id"], None, None))

    decided: set[tuple] = set()  # (run, i, symbol, model) with a decision row
    news_bars: set[tuple] = set()
    for row in news_rows:
        key = (row["run_id"], row["i"], row["symbol"], row["model"])
        decided.add(key)
        if row["news_bar"]:
            news_bars.add(key)
    news_bars |= {
        (c["run_id"], c["i"], c["symbol"], c["model"])
        for c in calls
        if c["kind"] == "price" and c["variant"] == WITH_NEWS
    }

    for (i, symbol), (run_id, record, written_at) in sorted(chosen.items()):
        key = (day, i, symbol)
        # Without a decision row (the bot stopped before writing it), whether it was a
        # news bar is unknown: the news strategy then needs a with-news answer.
        news_models = frozenset(
            m
            for m in PINNED_MODELS
            if (run_id, i, symbol, m) in news_bars or (run_id, i, symbol, m) not in decided
        )
        features = json.loads(record["features"]) if record and record["features"] else None
        quote = None
        if record and record["quote_t_ns"] is not None:
            quote = Tick(
                record["quote_t_ns"],
                symbol,
                Decimal(record["bid"]),
                Decimal(record["ask"]),
                _ns(record["quote_received_at"]),
            )
        decidable = bool(record and record["decidable"])
        if features is not None:
            out.features[key] = features
        out.cases.append(
            Case(
                day,
                i,
                symbol,
                quote,
                (features or {}).get("vol_1m_bps"),
                (features or {}).get("ret_15m_bps"),
                decidable,
                news_covered=record is not None and record["news_covered"] is not False,
                news_models=news_models,
                written_at=written_at,
            )
        )
    if out.cases:
        out.first_kappa = min(session.kappa(c.i) for c in out.cases)

    for n, call in enumerate(calls):
        model, price = call["model"], call["kind"] == "price"
        spent = out.cost.setdefault(model, {NO_NEWS: {}, WITH_NEWS: {}, "headline": 0.0})
        cost = _cost(call["usage"])
        if price:
            per_case = spent[call["variant"]]
            per_case[call["i"], call["symbol"]] = (
                per_case.get((call["i"], call["symbol"]), 0) + cost
            )
        else:
            spent["headline"] += cost
        if call["received_at"] is None or call["sent_at"] is None:
            continue  # no body: no decision and no identity observation
        case = variant = None
        if price:
            case = (day, call["i"], call["symbol"])
            same_run = chosen[call["i"], call["symbol"]][0] == call["run_id"]
            variant = call["variant"] if same_run else "another run's record"
        out.answers.append(
            Answer(
                _ns(call["received_at"]),
                _ns(call["sent_at"]),
                n,  # dispatch order
                model,
                call["class"],
                call["score"] if price else None,
                case,
                variant,
            )
        )
    return out


_VALID = "valid"  # decided exactly, in Decimal, when the quote was written
BATCH = 100_000


def _quote_files(paths: Paths, feed: str, day: date, symbols: Sequence[str]) -> list[str]:
    units = (Unit("quotes", feed, s, day) for s in symbols)
    return [str(u.path(paths)) for u in units if u.done(paths)]


def stream_ticks(
    paths: Paths, feed: str, days: Sequence[date], symbols: Sequence[str] = SYMBOLS
) -> Iterator[tuple[int, list[Tick]]]:
    """The execution feed of `days` (in order) as (time, updates in API order) groups."""

    def rows():
        for day in days:
            files = _quote_files(paths, feed, day, symbols)
            if not files:
                continue
            with duckdb.connect(config=DUCKDB_CONFIG) as db:
                cursor = db.execute(
                    f"SELECT ts_ns, symbol, bid, ask FROM read_parquet(?) WHERE {_VALID} "
                    "ORDER BY ts_ns, symbol, seq",
                    [files],
                )
                while batch := cursor.fetchmany(BATCH):
                    yield from batch

    for t, group in groupby(rows(), key=lambda r: r[0]):
        yield t, [Tick(t, symbol, Decimal(bid), Decimal(ask)) for t, symbol, bid, ask in group]


class SymbolQuotes:
    """One symbol-day's valid execution quotes as arrays, for B1 and B2 look-ups."""

    def __init__(self, paths: Paths, feed: str, day: date, symbol: str):
        self.symbol = symbol
        unit = Unit("quotes", feed, symbol, day)
        empty = np.zeros(0, dtype=np.int64)
        self.t, self._bid, self._ask = empty, empty, empty
        if unit.done(paths):
            with duckdb.connect(config=DUCKDB_CONFIG) as db:
                got = db.execute(
                    f"SELECT ts_ns, bid, ask FROM read_parquet(?) WHERE {_VALID} "
                    "ORDER BY ts_ns, seq",
                    [str(unit.path(paths))],
                ).fetchnumpy()
            self.t = np.asarray(got["ts_ns"], dtype=np.int64)
            self._bid, self._ask = got["bid"], got["ask"]

    def tick(self, n: int) -> Tick:
        return Tick(int(self.t[n]), self.symbol, Decimal(str(self._bid[n])),
                    Decimal(str(self._ask[n])))  # fmt: skip

    def __len__(self) -> int:
        return len(self.t)

    def __getitem__(self, n: int) -> Tick:
        if not 0 <= n < len(self.t):
            raise IndexError(n)
        return self.tick(n)

    def at(self, x: int) -> Tick | None:
        n = int(np.searchsorted(self.t, x, side="right"))
        return self.tick(n - 1) if n else None


def log_days(db) -> set[date]:
    """The sessions the shadow recorder ran in."""
    rows = db.execute("SELECT session FROM runs UNION SELECT session FROM snapshots").fetchall()
    return {date.fromisoformat(r[0]) for r in rows}


def coverage_days(shadow: Path) -> set[date]:
    out = set()
    for path in (shadow / "coverage").glob("*.json"):
        try:
            out.add(date.fromisoformat(path.stem))
        except ValueError:
            continue
    return out
