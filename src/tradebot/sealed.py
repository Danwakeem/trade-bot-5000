"""A sealed shadow session as simulator inputs (plan §1.7, §4.1, C5, C8.5).

Outage status comes ONLY from the sealed completion log, read by the hash in the session's
coverage record. The snapshot records, calls and judgments come from the shadow log, which
is opened as a private copy (`dashboard.snapshot`), never in place.

Prices are parsed from their stored decimal text into `Decimal`; sizes are not needed.
Nothing here prints or writes.
"""

import hashlib
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import groupby
from pathlib import Path

import numpy as np

from tradebot import status, store, strictjson
from tradebot.afterclose import SealError, seal_path, summary_path, verify_seal
from tradebot.decision import PINNED_MODELS
from tradebot.download import Unit
from tradebot.gate import Paths
from tradebot.news import SYMBOLS
from tradebot.sessions import Session
from tradebot.shadowlog import TABLES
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
    sha256: str | None = None  # the hash the coverage record names for them
    read: dict | None = None  # the hashes of the bytes this run read


@dataclass(frozen=True)
class Evidence:
    """What a session's files say now. Deciding what it means is the ledger's business."""

    coverage: str = "finished"  # status.COVERAGE
    record: dict = field(default_factory=dict, repr=False)  # as stored; its flags unbelieved
    sha256: str | None = None  # the seal hash the record names
    entries: list | None = field(default=None, repr=False)  # only if they match `sha256`
    coverage_sha256: str | None = None  # of the bytes read
    seal_file_sha256: str | None = None  # of the bytes read; None: no seal file


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def evidence(paths: Paths, day: date) -> Evidence:
    """The ONE read of a session's coverage record and seal: everything said about them,
    hashes included, comes from these bytes. A file that exists but cannot be read raises
    OSError: the run stops."""
    raw, seal = _read(summary_path(paths, day)), _read(seal_path(paths, day))
    read = {
        "coverage_sha256": None if raw is None else hashlib.sha256(raw).hexdigest(),
        "seal_file_sha256": None if seal is None else hashlib.sha256(seal).hexdigest(),
    }
    if raw is None:
        return Evidence("absent", **read)
    try:
        record = strictjson.loads(raw, strictjson.COVERAGE)
    except strictjson.IntegrityError:
        return Evidence("unreadable", **read)
    # The two forms after-close writes: at sealing time, and finished.
    flags = sum(name in record for name in status.FINISHED_FLAGS)
    if flags == 0 and record.get("completion_log_sha256") is not None:
        form = "sealing"
    elif flags == len(status.FINISHED_FLAGS) and "completion_log_sha256" in record:
        form = "finished"
    else:
        return Evidence("unreadable", **read)
    sha = record.get("completion_log_sha256")
    entries = None
    if sha is not None and seal is not None:
        try:
            entries = verify_seal(seal, sha, day)
        except SealError:
            pass
    return Evidence(form, record, sha, entries, **read)


def check_final(paths: Paths, day: date, sha256: str) -> None:
    """The final run's check (§7.6): the seal's bytes still hash to the value stored when
    S* was fixed, and the coverage record still names it."""
    try:
        found = evidence(paths, day)
    except OSError:
        found = Evidence("absent")
    if found.entries is None or found.sha256 != sha256 or found.seal_file_sha256 != sha256:
        raise IntegrityFailure(f"integrity failure: sealed log of {day}")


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
        cost = strictjson.loads(usage, dict)["cost"]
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

    # Dispatch order: the recorder's sequence number within a run, as live processing breaks
    # ties between receipts (step 1). Across runs: by run, whose ID starts with its start time.
    calls = _rows(db, "SELECT * FROM calls WHERE session = ? ORDER BY run_id, seq", day)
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
        features = None
        if record and record["features"]:
            features = strictjson.loads(record["features"], dict)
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
                n,  # position in dispatch order (run, seq)
                model,
                call["class"],
                call["score"] if price else None,
                case,
                variant,
            )
        )
    return out


_VALID = "valid"  # decided exactly, in Decimal, when the quote was written


def _quote_files(paths: Paths, feed: str, day: date, symbols: Sequence[str]) -> list[str]:
    units = (Unit("quotes", feed, s, day) for s in symbols)
    return [str(u.path(paths)) for u in units if u.done(paths)]


def stream_ticks(
    paths: Paths, feed: str, days: Sequence[date], symbols: Sequence[str] = SYMBOLS
) -> Iterator[tuple[int, list[Tick]]]:
    """The execution feed of `days` (in order) as (time, updates in API order) groups."""

    def rows():
        for day in days:
            if files := _quote_files(paths, feed, day, symbols):
                order = "ts_ns, symbol, seq"
                yield from store.stream_columns(files, "ts_ns, symbol, bid, ask", _VALID, order)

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
            got = store.read_arrays(unit.path(paths), "ts_ns, bid, ask", _VALID, "ts_ns, seq")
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
    """The sessions the shadow log holds any row of."""
    union = " UNION ".join(f"SELECT session FROM {table}" for table in TABLES)
    return {date.fromisoformat(r[0]) for r in db.execute(union).fetchall()}


# --- what shows that a session happened ---------------------------------------------------
#
# THE list of everything the shadow recorder and the after-close job write, relative to the
# data directory. A new writer must be added here: `tests/test_evidence.py` runs the real
# writers and fails on any file that is in neither list. Log rows are the other evidence:
# every table of `shadowlog.TABLES` (`log_days`).

_DAY = r"(\d{4}-\d{2}-\d{2})"
# (pattern, live): `live` files come only from a session run in shadow, so they alone show
# that the study had started. Execution quotes can also be downloaded as history.
SESSION_FILES = (
    (rf"shadow/recorded/date={_DAY}/.+", True),  # the live streams
    (rf"shadow/coverage/{_DAY}\.json(\..*)?", True),
    (rf"shadow/seals/{_DAY}\.completions\.json(\..*)?", True),
    (rf"market/quotes/feed=[a-z]+/date={_DAY}/.+", False),  # with or without the sidecar
)
# Written too, and no evidence of any particular session.
OTHER_FILES = (
    r"market/bars/.+",  # the next sessions' warm-up downloads a day's bars too
    r"shadow/decisions\.duckdb(\.wal)?",  # its ROWS are evidence
    r"shadow/model_status\.json(\..*)?",  # the models, across sessions
    r"(shadow|market)/(EVALUATION|SMOKE)",  # directory markers
)


def file_days(paths: Paths, live_only: bool = False) -> set[date]:
    """The sessions that have a file of `SESSION_FILES`."""
    out = set()
    for folder in (paths.shadow, paths.market):
        for path in folder.rglob("*"):
            relative = path.relative_to(paths.base).as_posix()
            for pattern, live in SESSION_FILES:
                match = re.fullmatch(pattern, relative)
                if match and (live or not live_only) and path.is_file():
                    try:
                        out.add(date.fromisoformat(match[1]))
                    except ValueError:
                        pass
    return out


def coverage_days(shadow: Path) -> set[date]:
    out = set()
    for path in (shadow / "coverage").glob("*.json"):
        try:
            out.add(date.fromisoformat(path.stem))
        except ValueError:
            continue
    return out


def seal_days(shadow: Path) -> set[date]:
    out = set()
    for path in (shadow / "seals").glob("*.completions.json"):
        try:
            out.add(date.fromisoformat(path.name.split(".")[0]))
        except ValueError:
            continue
    return out
