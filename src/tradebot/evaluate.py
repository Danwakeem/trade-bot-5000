"""Replay every sealed shadow session through the §4.1 simulator (`scripts/evaluate-sessions`).

Two outputs, from the same simulation:

- **counts** (printed, and `<data>/shadow/readiness.json`): qualifying trades per decision
  strategy, sample-day status and progress toward 20 days and 300 trades. They are official
  readiness evaluations (§7.6) only once M2 exists; before that they are labelled
  "provisional counts, not readiness";
- **the founder's provisional page** (D-0031), written to one owner-only file outside the
  repository and nowhere else. NO AGENT MAY READ IT. It is never an input to anything:
  `counts` is computed and written before it, and takes nothing from it.

P&L exists inside the simulator only (§6.2). Nothing here prints or logs a price, a P&L,
a score or a threshold; a failure prints the error's type alone.

The statistics and the final run (§7) are a later task. NO ORDERS are ever placed.
"""

import argparse
import fcntl
import os
import sys
import warnings
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

from tradebot import (
    afterclose,
    alpaca_data,
    b4,
    ledger,
    provisional,
    sealed,
    status,
    store,
    strictjson,
)
from tradebot import schedule as sch
from tradebot.alpaca_data import AlpacaData
from tradebot.costs import ZERO, Costs, exact
from tradebot.dashboard import snapshot
from tradebot.decision import PINNED_MODELS
from tradebot.gate import (
    M0,
    WINDOW_START,
    GateError,
    Paths,
    Permit,
    authorize,
    manifest_hash,
)
from tradebot.market import ET
from tradebot.news import SYMBOLS
from tradebot.sessions import Session
from tradebot.simulator import ACTIVE, CLOSED, MISMATCH, NOT_TESTED, Copy, Result, Simulator
from tradebot.strategies import (
    NO_NEWS,
    WITH_NEWS,
    Completed,
    ModelStrategy,
    Momentum,
    Scored,
    Threshold,
    b1_daily,
    b1_hold,
    b2_candidates,
    run_b2,
)
from tradebot.support import Tick

B4_NAME = "B4-no-news"
B4_NEWS = "pending M1"
PRE_M2 = "provisional counts, not readiness"
OFFICIAL = "official readiness counts"
NICE = 10


# --- the frozen inputs: M0, M2, the B4 fit ---------------------------------------------


def load_m2(root: Path, m0: M0) -> Decimal | None:
    """The CAT per-share rate of M2 (§6.2), or None if there is no M2. An M2 that exists
    and is not exactly right is an error. The plan fixes M2's content, not its file format;
    this reads M0's format: {"manifest": "M2", "sha256": ..., "body": {"m0_sha256": ...,
    "cat_per_share": "<decimal text>"}}."""
    path = Path(root) / "manifest" / "M2.json"
    if not os.path.lexists(path):
        return None
    refused = GateError("M2 exists but is not valid")
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise refused
        # Explicit checks, never `assert`: `python -O` must not skip them.
        shape = {"manifest": str, "sha256": str, "body": {"m0_sha256": str, "cat_per_share": str}}
        document = strictjson.loads(path.read_bytes(), shape)
        body = document["body"]
        if document["manifest"] != "M2" or body["m0_sha256"] != m0.sha256:
            raise refused
        if document["sha256"] != manifest_hash(body):
            raise refused
        rate = Decimal(body["cat_per_share"])
        if not (rate.is_finite() and rate >= 0):
            raise refused
    except Exception:
        raise refused from None
    return rate


def threshold_of(record: Mapping) -> Threshold | None:
    if "not_tested" in record:
        return None
    return Threshold(float(record["theta"]), strict=record["comparator"] == ">")


def load_b4(root: Path, m0: M0) -> tuple[b4.Fit | None, Threshold | None]:
    """The frozen B4-no-news fit, hash-checked against M0, and its threshold."""
    entry = m0.body["b4_no_news"]
    if "not_computable" in entry:
        return None, None
    try:
        path = Path(root) / "manifest" / "b4_no_news.json"
        document = strictjson.loads(path.read_bytes(), dict)
        fitted = b4.frozen(document, entry["coefficients_sha256"])
    except Exception:
        raise GateError("the B4 fit is missing or does not match M0") from None
    return fitted, threshold_of(entry["threshold"])


def calendar_sessions(calendar) -> list[Session]:
    """Alpaca's calendar from the first window session: session number n is entry n - 1."""
    out = []
    for row in sorted(calendar, key=lambda s: s.day):
        if row.day < WINDOW_START:
            continue
        times = (row.open.astimezone(ET).time(), row.close.astimezone(ET).time())
        if times not in ((time(9, 30), time(16)), (time(9, 30), time(13))):
            raise GateError(f"unexpected session hours on {row.day}")
        out.append(Session(row.day, half=times[1] == time(13)))
    return out


# --- what the ledger decides -------------------------------------------------------------
#
# A session's status is `status.session_status` of its inputs, and nothing else. The files
# are read once per run; flags stored in them are recomputed, not believed. After S* the
# ledger's statuses are final and only a missing file stops a run.


class _Log:
    """The copy of the shadow log, as `afterclose.case_status` reads it."""

    def __init__(self, db):
        self._db = db

    def rows(self, sql: str, parameters: list) -> list[dict]:
        cursor = self._db.execute(sql, parameters)
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def seal_state(found: sealed.Evidence, relied: str | None) -> str:
    actual, named = found.seal_file_sha256, found.sha256
    if actual is None:
        return "gone" if named or relied else "absent"
    if relied and (named or not found.record.get("unsealable")):
        if actual != relied or named != relied:
            return "mismatch"
    if named is None:
        return "unnamed"
    return "verified" if found.entries is not None else "mismatch"


def inputs_of(
    permit: Permit,
    db,
    session: Session,
    found: sealed.Evidence,
    previous: Mapping | None,
    later_closes: int,
    symbols: Sequence[str],
    traces: bool,
) -> status.Inputs:
    """Everything the table asks, recomputed from the files (§1.7)."""
    paths, feed = permit.paths, permit.require_m0().exec_feed
    day = alpaca_data.Session(
        session.date,
        datetime.fromtimestamp(session.open // 1_000_000_000, ET),
        datetime.fromtimestamp(session.close // 1_000_000_000, ET),
    )
    if previous is None:
        recorded, relied = status.NEW, None
    elif "status" not in previous:
        recorded, relied = status.LISTED, previous["seal_sha256"]
    else:
        relied = previous["seal_sha256"]
        recorded = previous["status"]
        if recorded == status.PENDING:
            recorded = status.DISTRUSTED if previous["distrusted"] else status.WAITING
    seal = seal_state(found, relied)
    wanted = afterclose.session_units(day, symbols)
    quotes = [u for u in wanted if u.kind == "quotes"]  # warm-up also fetches bars
    if all(u.done(paths) for u in wanted):
        downloads = "complete"
    else:
        downloads = "partial" if any(u.done(paths) for u in quotes) else "none"
    execution = afterclose.execution_coverage(paths, day, feed, symbols)
    execution_ok = all(c["passes"] for c in execution.values())
    entries = found.entries if seal == "verified" else None
    cases = afterclose.case_status(_Log(db), session.date, entries or [])
    support = sum(c["support"] for c in cases)
    support_ok = support * 2 >= len(symbols) * len(day.eligible_bars())
    record = found.record
    return status.Inputs(
        recorded=recorded,
        coverage=found.coverage,
        seal=seal,
        downloads=downloads,
        execution_ok=execution_ok,
        support_ok=support_ok,
        contradiction=found.coverage == "finished"
        and status.contradicts(
            record, seal == "verified", downloads == "complete", execution_ok, support_ok
        ),
        traces=traces,
        claims_unsealable=record.get("unsealable") is True and record.get("completed") is False,
        retries_used=len(record.get("retried_after", [])) >= sch.RETRIES,
        window_over=later_closes >= sch.RETRIES,
    )


def hashes_of(found: sealed.Evidence) -> dict:
    return {"coverage_sha256": found.coverage_sha256, "seal_sha256": found.seal_file_sha256}


def _view(entry: Mapping | None, found: sealed.Evidence) -> sealed.SessionStatus:
    """How a recorded status is reported and simulated."""
    if entry is None:
        return sealed.SessionStatus(sealed.UNRESOLVED, False, read=hashes_of(found))
    label = {
        status.SAMPLE_DAY: sealed.SAMPLE,
        status.UNSEALABLE: sealed.UNSEALABLE,
        status.PENDING: sealed.MISMATCHED if entry["distrusted"] else sealed.UNRESOLVED,
    }.get(entry["status"])
    if label is None:
        label = sealed.MISMATCHED if entry["reason"] == status.MISMATCH else sealed.NOT_SAMPLE
    trusted = not entry["distrusted"] and found.sha256 == entry["seal_sha256"]
    return sealed.SessionStatus(
        label,
        entry["status"] != status.PENDING,
        found.entries if trusted else None,
        entry["seal_sha256"],
        hashes_of(found),
    )


@dataclass
class Evaluation:
    sessions: list[Session]  # the simulated ones: every regular session from shadow start
    numbers: dict[date, int]  # session number from 2026-11-17
    statuses: dict[date, sealed.SessionStatus]
    result: Result = field(repr=False)
    not_tested: dict[str, str]  # model -> reason
    thresholds: dict[tuple[str, str], Threshold | None] = field(repr=False)
    cost: dict = field(repr=False)  # day -> `sealed.Loaded.cost`

    def sample_days(self) -> list[date]:
        return [s.date for s in self.sessions if self.statuses[s.date].status == sealed.SAMPLE]

    def frozen_in(self, model: str) -> int | None:
        """The number of the session containing Φ_m: the first not closed before it."""
        phi = self.result.freezes.get(model)
        if phi is None:
            return None
        return next((self.numbers[s.date] for s in self.sessions if phi <= s.close), None)

    def last_number(self, model: str) -> float:
        """§7.2: a frozen model's sample ends with the session containing Φ_m."""
        frozen = self.frozen_in(model)
        return float("inf") if frozen is None else frozen

    def qualifying(self, model: str, strategy: str, through: int | None = None) -> list:
        """§7.1: CLOSED trades from cases in support on sample days, in the model's copy."""
        end = min(self.last_number(model), float("inf") if through is None else through)
        days = {d for d in self.sample_days() if self.numbers[d] <= end}
        return [
            p
            for p in self.result.positions(model, strategy)
            if p.state == CLOSED and p.case[0] in days
        ]

    def progress(self, through: int) -> dict[str, sch.Progress]:
        """Counts only, for evaluation number `through` (§7.6)."""
        out = {}
        for model in PINNED_MODELS:
            for news in (False, True):
                variant = WITH_NEWS if news else NO_NEWS
                name = f"{model}:{variant}"
                reason = self.not_tested.get(model)
                if reason is None and self.thresholds[model, variant] is None:
                    reason = "no threshold in M0"
                end = min(self.last_number(model), through)
                days = sum(self.numbers[d] <= end for d in self.sample_days())
                trades = len(self.qualifying(model, name, through))
                out[name] = sch.Progress(trades, days, self.frozen_in(model), reason)
        return out


class Refusal(GateError):
    """A session of the prefix cannot be judged."""


class Study:
    """The sessions from the first shadow one, judged ONE AT A TIME in session order. An
    evaluation of session N judges and simulates sessions up to N and nothing later: what
    is wrong with a later session cannot touch it (§7.6)."""

    def __init__(self, permit, book, db, calendar, now: int, costs: Costs, symbols):
        m0, paths = permit.require_m0(), permit.paths
        self.permit, self.book, self.db = permit, book, db
        self.costs, self.symbols = costs, symbols
        self.numbers = {s.date: n for n, s in enumerate(calendar, 1)}
        self.closed = [s for s in calendar if s.close < now]
        self.known = book.listed() | book.sessions()
        logged = sealed.log_days(db)
        started = logged | sealed.coverage_days(paths.shadow) | sealed.seal_days(paths.shadow)
        self.traces = logged | sealed.file_days(paths)
        # Downloaded history alone does not start the study.
        began = [s.date for s in self.closed if s.date in started | set(self.known)]
        seen = started | set(self.known) | self.traces
        last = max((s.date for s in self.closed if s.date in seen), default=None)
        self.sessions = [s for s in calendar if began and began[0] <= s.date <= last]
        self.fitted, self.b4_threshold = load_b4(paths.root, m0)  # read once
        self.statuses: dict[date, sealed.SessionStatus] = {}
        self.loaded: dict = {}

    def judge(self, session: Session, record: bool) -> None:
        """Read the session's inputs once, take `status.session_status` of them, and with
        `record` (never after S*) put a change in the ledger. Raises Refusal."""
        day = session.date
        if day in self.statuses:
            return
        previous = self.known.get(day)
        try:
            found = sealed.evidence(self.permit.paths, day)
            later = sum(s.date > day for s in self.closed)
            inputs = inputs_of(
                self.permit, self.db, session, found, previous, later, self.symbols,
                day in self.traces,
            )  # fmt: skip
            outcome = status.session_status(inputs)
            entry = previous if previous is not None and "status" in previous else None
            if self.book.trigger is None:
                if outcome.kind == status.REFUSE:
                    raise Refusal(f"session {day}: refusing: {outcome.reason}")
                new = {
                    "status": outcome.kind,
                    # a final status keeps the reason it was given
                    "reason": outcome.reason or (entry["reason"] if entry else None),
                    "distrusted": outcome.distrusted,
                    "seal_sha256": (previous or {}).get("seal_sha256") or found.sha256,
                }
                if outcome.kind == status.PENDING and inputs.coverage == "absent":
                    new = None  # nothing exists to record yet
                if new and (entry is None or any(entry[k] != v for k, v in new.items())):
                    if record:
                        self.book.append(
                            "session", date=day.isoformat(), read=hashes_of(found), **new
                        )
                        entry = self.book.entries[-1]
                    else:
                        entry = new
            elif previous is not None and outcome.reason in (
                status.NO_COVERAGE,
                status.NO_SEAL,
                status.LOST_DATA,
            ):
                raise Refusal(f"session {day}: refusing: {outcome.reason}")
            view = _view(entry, found)
            loaded = sealed.load_session(self.db, session, view.entries)
        except Refusal:
            raise
        except strictjson.IntegrityError as error:
            raise Refusal(f"session {day}: refusing: {error}") from None
        self.statuses[day], self.loaded[day] = view, loaded

    def evaluation(self, through: date | None = None) -> Evaluation:
        """The simulator from scratch over the judged sessions up to `through` (§7.6)."""
        sessions = [
            s
            for s in self.sessions
            if s.date in self.statuses and (through is None or s.date <= through)
        ]
        return _simulate(self, sessions)


def simulate(
    permit: Permit,
    calendar: Sequence[Session],
    now: int,
    costs: Costs,
    symbols: Sequence[str] = SYMBOLS,
    book: ledger.Ledger | None = None,
) -> Evaluation | None:
    """Judge every session, recording it, and simulate them all. None: there is nothing."""
    book = ledger.load(permit) if book is None else book
    with opened(permit, book, calendar, now, costs, symbols) as study:
        if study is None:
            return None
        for session in study.sessions:
            study.judge(session, record=True)
        return study.evaluation()


@contextmanager
def opened(permit, book, calendar, now, costs, symbols):
    """A `Study` over a private copy of the shadow log (never the original), or None."""
    permit.require_m0()
    paths = permit.paths
    if not paths.log.is_file():
        if set(book.sessions()) | set(book.listed()) | sealed.coverage_days(paths.shadow):
            raise GateError("the shadow log is missing: refusing")
        yield None
        return
    with snapshot.opened(paths.log) as db:
        study = Study(permit, book, db, calendar, now, costs, symbols)
        yield study if study.sessions else None


def _simulate(study: Study, sessions: list[Session]) -> Evaluation:
    permit, costs, symbols = study.permit, study.costs, study.symbols
    m0, paths = permit.require_m0(), permit.paths
    numbers, fitted, b4_threshold = study.numbers, study.fitted, study.b4_threshold
    statuses = {s.date: study.statuses[s.date] for s in sessions}
    loaded = {s.date: study.loaded[s.date] for s in sessions}

    not_tested = {m: pin.not_tested for m, pin in m0.models.items() if pin.not_tested}
    first_kappa = min((x.first_kappa for x in loaded.values() if x.first_kappa), default=None)
    for one in loaded.values():
        for answer in one.answers:  # §3.4: before the first shadow snapshot
            if answer.kind == MISMATCH and first_kappa and answer.received < first_kappa:
                not_tested.setdefault(answer.model, "identity changed before the window")

    thresholds = {
        (m, v): None if m in not_tested else threshold_of(m0.body["thresholds"][f"{m}|{v}"])
        for m in PINNED_MODELS
        for v in (NO_NEWS, WITH_NEWS)
    }
    cases = [c for one in loaded.values() for c in one.cases]
    scores = {}
    if fitted is not None:
        scored = [c for c in cases if c.decidable]
        features = [loaded[c.session].features[c.key] for c in scored]
        values = fitted.score(features, [c.symbol for c in scored])
        scores = {c.key: float(v) for c, v in zip(scored, values, strict=True)}
    b3 = threshold_of(m0.body["thresholds"]["b3"])
    copies = [
        Copy(
            m,
            m,
            (
                ModelStrategy(m, False, thresholds[m, NO_NEWS]),
                ModelStrategy(m, True, thresholds[m, WITH_NEWS]),
                Momentum(b3),
                Scored(B4_NAME, b4_threshold, scores),
            ),
        )
        for m in PINNED_MODELS
    ]
    result = Simulator(
        sessions=sessions,
        cases=cases,
        answers=[a for one in loaded.values() for a in one.answers],
        copies=copies,
        costs=costs,
        models={m: NOT_TESTED if m in not_tested else ACTIVE for m in PINNED_MODELS},
        news_entitled=m0.news_entitlement,
        stream=sealed.stream_ticks(paths, m0.exec_feed, [s.date for s in sessions], symbols),
    ).run()
    cost = {day: one.cost for day, one in loaded.items()}
    return Evaluation(sessions, numbers, statuses, result, not_tested, thresholds, cost)


# --- counts and readiness ----------------------------------------------------------------


def strategy_rows(progress: Mapping[str, sch.Progress], settled: Mapping) -> list[dict]:
    rows = []
    for name, p in progress.items():
        model, variant = name.rsplit(":", 1)
        state = settled.get(name)
        if state is None and p.not_tested:
            state = f"not tested ({p.not_tested})"
        rows.append(
            {"model": model, "variant": variant, "trades": p.trades,
             "sample_days": p.sample_days, "status": state or "collecting"}
        )  # fmt: skip
    return rows


def session_rows(ev: Evaluation, through: float) -> list[dict]:
    return [
        {
            "date": s.date.isoformat(),
            "number": ev.numbers[s.date],
            "status": ev.statuses[s.date].status,
        }
        for s in ev.sessions
        if ev.numbers[s.date] <= through
    ]


def run_evaluations(study: Study) -> None:
    """Append every readiness evaluation that can now run (§7.6), in session order, judging
    each session only when its turn comes. One already in the ledger is never run again.
    Stops at S*, or at a pending session. Raises Refusal at a session that cannot be judged.
    Refused before M2."""
    book = study.book
    if book.cat_per_share is None:
        raise GateError("M2 does not exist: no official readiness counts (plan §7.6)")
    within = {s.date: s for s in study.sessions}
    first = study.sessions[0].date
    for number, session in enumerate(study.closed[: sch.DEADLINE_SESSION], 1):
        if book.trigger is not None:
            return
        day = session.date
        if day in within:
            study.judge(within[day], record=True)
        if number <= len(book.evaluations()):
            continue
        if day >= first and (day not in study.statuses or not study.statuses[day].resolved):
            return
        ev = study.evaluation(day)
        progress = ev.progress(number)
        settled = {name: sch.settle(p, number) for name, p in progress.items()}
        if number == sch.DEADLINE_SESSION:
            settled = {n: s or sch.DEADLINE_SHORT for n, s in settled.items()}
        book.append(
            "evaluation",
            number=number,
            triggers=all(settled.values()),
            strategies=strategy_rows(progress, settled),
            sessions=session_rows(ev, number),
            sample=[
                {"date": d.isoformat(), "completion_log_sha256": ev.statuses[d].sha256}
                for d in ev.sample_days()
            ],
            inputs=[{"date": d.isoformat()} | s.read for d, s in ev.statuses.items()],
        )


def counts(ev: Evaluation | None, book: ledger.Ledger, as_of: datetime) -> dict:
    """What may be shown before the run (§6.2): counts, statuses and coverage only. Once
    M2 is in the ledger, the last evaluation recorded there and nothing else."""
    official = book.cat_per_share is not None
    last = (book.evaluations() or [None])[-1]
    if not official:
        progress = ev.progress(max(ev.numbers[s.date] for s in ev.sessions))
        strategies, sessions = strategy_rows(progress, {}), session_rows(ev, float("inf"))
    elif last is not None:
        strategies, sessions = last["strategies"], last["sessions"]
    else:
        strategies, sessions = strategy_rows(ev.progress(0), {}), []
    return {
        "label": OFFICIAL if official else PRE_M2,
        "official": official,
        "generated_at": as_of.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "trades_target": sch.MIN_TRADES,
        "sample_days_target": sch.MIN_SAMPLE_DAYS,
        "evaluated_through_session": (last["number"] if last else 0) if official else None,
        "trigger_session": book.trigger["number"] if book.trigger else None,
        "strategies": strategies,
        "b4_news": B4_NEWS,
        "sessions": sessions,
    }


def check_selected_seals(paths: Paths, selection: Mapping) -> None:
    """The final run's integrity check, over the sample fixed with S* (`Ledger.trigger`),
    against the hashes stored there."""
    for entry in selection["sample"]:
        day = date.fromisoformat(entry["date"])
        sealed.check_final(paths, day, entry["completion_log_sha256"])


# --- B1 ----------------------------------------------------------------------------------


@exact
def _day_trades(positions: Sequence) -> list[tuple]:
    return [(p.symbol, p.shares, p.entry, p.duration) for p in positions]


def b1(permit: Permit, ev: Evaluation, model: str, strategy: str, costs: Costs) -> dict:
    """B1 matched to strategy Z (§5.2): day -> (P&L, flagged symbols), over the sample days
    of the copy. P&L: for the final run; never printed or logged (§6.2)."""
    feed, sessions = permit.require_m0().exec_feed, {s.date: s for s in ev.sessions}
    positions = ev.qualifying(model, strategy)
    out = {}
    for day in sorted({p.case[0] for p in positions}):
        trades = _day_trades([p for p in positions if p.case[0] == day])
        session = sessions[day]
        holds = {
            symbol: b1_hold(
                sealed.SymbolQuotes(permit.paths, feed, day, symbol),
                session.sigma(session.eligible_bars[0]),
                session.flat,
            )
            for symbol in {t[0] for t in trades}
        }
        out[day] = b1_daily(trades, holds, day, costs)
    return out


# --- the founder's provisional page (D-0031) ---------------------------------------------


class PointQuotes:
    """`fresh_at` for exactly the instants B2 can ask about, from one pass per symbol-day."""

    def __init__(self, permit: Permit, ev: Evaluation, wanted: Mapping[tuple, set]):
        feed = permit.require_m0().exec_feed
        self._at: dict[tuple[str, int], Tick] = {}
        for (day, symbol), instants in wanted.items():
            quotes = sealed.SymbolQuotes(permit.paths, feed, day, symbol)
            for x in instants:
                tick = quotes.at(x)
                if tick is not None and x - tick.t <= 5_000_000_000:
                    self._at[symbol, x] = tick

    def fresh_at(self, symbol: str, x: int) -> Tick | None:
        return self._at.get((symbol, x))


def _bps(dollars: Decimal | float, notional: Decimal) -> float:
    return float(dollars) * 1e4 / float(notional)


def _row(key: tuple, trades: int, values: Sequence[Sequence[float]]) -> dict:
    """`values`: per trade, (gross, spread, fees, model) in bps. Net is what is left."""
    strategy, model, variant = key
    row = {"strategy": strategy, "model": model, "variant": variant, "trades": trades}
    if not values:
        return row | dict.fromkeys(provisional.VALUES)
    means = [sum(column) / len(values) for column in zip(*values, strict=True)]
    gross, spread, fees, model_cost = means
    net = gross - spread - fees - model_cost
    return row | dict(zip(provisional.VALUES, (*means, net), strict=True))


def model_spend(ev: Evaluation, model: str, variant: str) -> float:
    """PROVISIONAL PAGE ONLY (the plan fixes no attribution): the recorded cost of every
    call the strategy depends on, over its sample days. No-news: its no-news price calls.
    News: its with-news calls, the no-news calls of cases that had no with-news call, and
    the headline calls."""
    total = 0.0
    for day in ev.sample_days():
        if ev.numbers[day] > ev.last_number(model) or model not in ev.cost[day]:
            continue
        spent = ev.cost[day][model]
        if variant == NO_NEWS:
            total += sum(spent[NO_NEWS].values())
        else:
            total += sum(spent[WITH_NEWS].values()) + spent["headline"]
            total += sum(v for k, v in spent[NO_NEWS].items() if k not in spent[WITH_NEWS])
    return total


@exact
def _parts(position) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """(gross, spread, fees, notional) in dollars. Gross is mid to mid: from the mid of the
    fill quote to the mid of the exit-reference quote, so gross - spread - fees is net."""
    parts = position.cost_parts()
    net_of_spread = position.shares * (position.exit_price - position.entry)
    return (
        net_of_spread + parts["spread"],
        parts["spread"],
        parts["fees"],
        position.shares * position.entry,
    )


def _simulated_row(key: tuple, positions: Sequence, spend: float) -> dict:
    values = []
    for p in positions:
        gross, spread, fees, notional = _parts(p)
        share = spend / len(positions)
        values.append(
            (_bps(gross, notional), _bps(spread, notional), _bps(fees, notional),
             _bps(share, notional))
        )  # fmt: skip
    return _row(key, len(positions), values)


def _b2_rows(permit: Permit, ev: Evaluation, costs: Costs, replicates: int) -> list[dict]:
    """B2 matched to each decision strategy: Z's count; per-trade means over every trade of
    every accepted replicate."""
    flats = {s.date: s.flat for s in ev.sessions}
    matched, wanted = {}, {}
    for model in PINNED_MODELS:
        cutoff = ev.result.cutoff(model)
        for variant in (NO_NEWS, WITH_NEWS):
            trades = [
                Completed(p.case[0], p.symbol, p.f, p.duration)
                for p in ev.qualifying(model, f"{model}:{variant}")
            ]
            matched[model, variant] = trades
            for t in trades:
                instants = wanted.setdefault((t.session, t.symbol), set())
                for sigma in b2_candidates(t, ev.result.sigmas, flats, cutoff):
                    instants.update((sigma, sigma + t.h))
    book = PointQuotes(permit, ev, wanted)
    rows = []
    for (model, variant), trades in matched.items():
        total, count = [0.0, 0.0, 0.0, 0.0], [0]

        def accept(replicate, total=total, count=count):
            for t in replicate:
                buy = book.fresh_at(t.symbol, t.entry)
                sell = book.fresh_at(t.symbol, t.exit)
                buy_mid = float(buy.bid + buy.ask) / 2
                sell_mid = float(sell.bid + sell.ask) / 2
                notional = float(t.ask) * t.shares
                fees = costs.buy_fees(t.shares) + costs.sell_fees(
                    t.session, t.shares, t.shares * t.bid
                )
                spread = (float(t.ask) - buy_mid) + (sell_mid - float(t.bid))
                total[0] += (sell_mid - buy_mid) * t.shares * 1e4 / notional
                total[1] += spread * t.shares * 1e4 / notional
                total[2] += float(fees) * 1e4 / notional
                count[0] += 1

        if trades:
            run_b2(
                trades,
                ev.result.sigmas,
                flats,
                ev.result.cutoff(model),
                book,
                costs,
                wanted=replicates,
                max_tries=10 * replicates,
                accept=accept,
            )
        values = [[v / count[0] for v in total]] if count[0] else []
        rows.append(_row(("B2", model, variant), len(trades), values))
    return rows


def provisional_document(
    permit: Permit, ev: Evaluation, costs: Costs, replicates: int = 1000
) -> dict:
    """The D-0031 fields. FOR THE FOUNDER'S FILE ONLY: never print, log or reuse it."""
    rows = []
    for strategy, model, variant in provisional.row_keys():
        if strategy == "B2":
            continue
        name = {"decision": f"{model}:{variant}", "B3": "B3", "B4": B4_NAME}[strategy]
        positions = ev.qualifying(model, name)
        spend = model_spend(ev, model, variant) if strategy == "decision" else 0.0
        rows.append(_simulated_row((strategy, model, variant), positions, spend))
    rows += _b2_rows(permit, ev, costs, replicates)
    return provisional.check({"rows": rows})


# --- the command -------------------------------------------------------------------------


def evaluate(
    data: Path,
    calendar,
    now: datetime,
    report: Callable[[str], None] = print,
    symbols: Sequence[str] = SYMBOLS,
    replicates: int = 1000,
) -> int:
    """Process every sealed session. Idempotent: what the ledger has decided stays."""
    permit = authorize(Path(data), smoke=False)
    permit.require_m0()
    with locked(permit):
        book = ledger.load(permit)  # refuse before anything is computed or written
        rate = load_m2(permit.paths.root, permit.require_m0())
        if book.cat_per_share is not None:
            if rate is None or str(rate) != book.cat_per_share:
                raise GateError("M2 is missing or differs from the one the ledger records")
        elif rate is not None:
            book.append("m2", cat_per_share=str(rate))
        # Before M2 the CAT rate is unknown: provisional output counts it as zero.
        costs = Costs(cat_per_share=ZERO if rate is None else rate)
        sessions = calendar_sessions(calendar)
        instant = store.to_ns(now)
        with opened(permit, book, sessions, instant, costs, symbols) as study:
            if study is None:
                report("nothing to evaluate: no recorded session has been through after-close")
                return 0
            if rate is None:  # no evaluations yet: judge and record every session
                for session in study.sessions:
                    study.judge(session, record=True)
            else:
                # A refusal here ends the run: no counts and no page.
                run_evaluations(study)
                # For the page only: judged without recording, up to the first refusal. One
                # inside S*'s prefix still stops the run; one anywhere else touches nothing.
                for session in study.sessions:
                    try:
                        study.judge(session, record=False)
                    except Refusal:
                        found = book.trigger
                        if found and study.numbers[session.date] <= found["number"]:
                            raise
                        break
            ev = study.evaluation()
            # Counts first, from the simulation alone: nothing provisional can reach them.
            summary = counts(ev, book, now)
            book.checkpoint(summary)
            for line in count_lines(summary):
                report(line)
            document = provisional_document(permit, ev, costs, replicates)
            store.write_private(permit, provisional.encode(document))
            report("the founder's provisional file was replaced (its content is not shown)")
    return 0


@contextmanager
def locked(permit: Permit):
    """One evaluation at a time: the ledger has one writer."""
    folder = os.open(permit.paths.shadow, os.O_RDONLY)
    try:
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise GateError("another evaluation is running") from None
        yield
    finally:
        os.close(folder)


def initialise(data: Path) -> None:
    """Create the readiness ledger, once, listing every session already recorded."""
    permit = authorize(Path(data), smoke=False)
    permit.require_m0()
    shadow = permit.paths.shadow
    listed = []
    for day in sorted(sealed.coverage_days(shadow) | sealed.seal_days(shadow)):
        found = sealed.evidence(permit.paths, day)
        terminal = found.record.get("unsealable") is True
        if found.sha256 is not None and found.seal_file_sha256 is None and not terminal:
            raise GateError(f"session {day}: refusing: {status.NO_SEAL}")
        listed.append({"date": day.isoformat()} | hashes_of(found))
    ledger.initialise(permit, listed)


def count_lines(summary: Mapping) -> list[str]:
    lines = [f"== {summary['label']} =="]
    for s in summary["sessions"]:
        lines.append(f"session {s['number']} {s['date']}: {s['status']}")
    for s in summary["strategies"]:
        lines.append(
            f"{s['model']}:{s['variant']}: trades {s['trades']}/{summary['trades_target']}, "
            f"sample days {s['sample_days']}/{summary['sample_days_target']}, {s['status']}"
        )
    lines.append(f"B4-news: {summary['b4_news']}")
    if summary["official"]:
        lines.append(f"evaluated through session {summary['evaluated_through_session']}")
        lines.append(f"trigger session S*: {summary['trigger_session']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="evaluate-sessions", description=__doc__, allow_abbrev=False
    )
    default = Path(os.environ.get("TRADEBOT_DATA") or Path(__file__).parents[2] / "data")
    parser.add_argument("--data", type=Path, default=default, help="data directory")
    parser.add_argument(
        "--init", action="store_true", help="create the readiness ledger, once, and exit"
    )
    args = parser.parse_args(argv)
    warnings.simplefilter("ignore")  # a library warning could quote a value
    os.nice(NICE)  # never compete with the recorder
    try:
        if args.init:
            initialise(args.data)
            print("the readiness ledger was created")
            return 0
        now = datetime.now(UTC)
        calendar = AlpacaData().calendar(WINDOW_START, now.astimezone(ET).date())
        return evaluate(args.data, calendar, now)
    except (GateError, sealed.IntegrityFailure) as error:
        print(f"refused: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
    except BaseException as error:  # a message or traceback could hold a price or P&L
        print(f"failed: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
