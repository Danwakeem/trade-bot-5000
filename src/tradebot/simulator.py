"""The event procedure of the edge-test plan, §4.1: the only normative definition.

All events with one timestamp `x` are processed in the plan's steps, in order:
1 freezes and answers, 2 execution-quote updates, 3 scheduled triggers, 4 daily-loss
check, 5 entry-window ends, 6 snapshots, 7 submissions. Method names carry the step
numbers. Nothing here places a real order.

P&L is computed because the daily-loss check needs it. It is never printed or logged
(§6.2): `Result.counts()` is what may be shown before the run.
"""

import heapq
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from tradebot.costs import CENT, ZERO, Costs, ceil_cent, exact, floor_cent, money, size
from tradebot.sessions import MS, SEC, Session, is_fresh
from tradebot.strategies import (
    EQUITY,
    MAX_EXPOSURE,
    MAX_POSITIONS,
    NO_NEWS,
    Completed,
    ModelStrategy,
    Momentum,
    Strategy,
    Threshold,
    shares_for,
)
from tradebot.support import Tick

SEND_LIMIT = 100 * MS  # a price call not sent by kappa + 100 ms is unsent
LATENCY_LIMIT = 1000 * MS
TIME_EXIT = 300 * SEC
ENTRY_WINDOW = 60 * SEC  # after tau
DAILY_LOSS_LIMIT = EQUITY * Decimal("0.01")  # D-0006
MIN_DISTANCE = Decimal("0.02")  # §4.2

PENDING, OPEN, CLOSING, CLOSED, CANCELLED = "PENDING", "OPEN", "CLOSING", "CLOSED", "CANCELLED"
LIVE = (OPEN, CLOSING, PENDING)
ACTIVE, FROZEN, NOT_TESTED = "active", "frozen", "not tested"
FAILURE, MISMATCH, MATCH = "failure", "mismatch", "match"  # §3.3 classes

CaseKey = tuple[date, int, str]  # session, bar index, symbol


@dataclass(frozen=True)
class Case:
    """The snapshot record (step 6). `quote` is Q_i: the only quote used for the limit
    price, the size, the spread and the distance D.
    """

    session: date
    i: int
    symbol: str
    quote: Tick | None
    vol_1m_bps: float | None
    ret_15m_bps: float | None = None
    decidable: bool = True
    news_covered: bool = True
    news_bar: bool = False
    computed: bool = True  # False: the bot was down at kappa and dispatched nothing
    # The stamp taken (monotonic clock, on the simulator's time scale) when the snapshot
    # record's commit returned; None: it never did. Only this stamp decides an outage, not
    # when the completion entry itself was logged. No default (rule C8.5).
    written_at: int | None = field(kw_only=True)

    @property
    def key(self) -> CaseKey:
        return (self.session, self.i, self.symbol)


@dataclass(frozen=True)
class Answer:
    """One response body received, already classified per §3.3.

    `score` is P(up) when the class is MATCH and every check passed, else None.
    `order` is the dispatch order. News (headline) calls carry no case.
    """

    received: int
    sent: int
    order: int
    model: str
    kind: str  # FAILURE | MISMATCH | MATCH
    score: float | None = None
    case: CaseKey | None = None
    variant: str | None = None  # NO_NEWS | WITH_NEWS for price calls

    @property
    def is_price(self) -> bool:
        return self.case is not None


def _of(*types):
    def check(value, what):
        if value is not None and type(value) not in types:
            raise TypeError(f"{what} cannot be a {type(value).__name__}")

    return check


def _optional_money(value, what):
    if value is not None:
        money(value, what)


# What a position's fields accept, on creation and on every later write.
_POSITION_CHECKS = {
    "symbol": _of(str),
    "case": _of(tuple),
    "sigma": _of(int),
    "limit": money,
    "shares": size,
    "window_end": _of(int),
    "vol_1m_bps": lambda value, what: None,  # a float64 feature, fixed with the order
    "quote_spread": money,
    "state": _of(str),
    "f": _of(int),
    "entry": _optional_money,
    "stop": _optional_money,
    "target": _optional_money,
    "fill_quote": _of(Tick),
    "reason": _of(str),
    "g": _of(int),
    "exit_time": _of(int),
    "exit_price": _optional_money,
    "exit_quote": _of(Tick),
    "close_quote": _of(Tick),
    "low_quote": _of(Tick),
    "imputed": _of(bool),
    "fees": money,
}
# The order itself never changes; what an event establishes is written once.
_FIXED = {"symbol", "case", "sigma", "limit", "shares", "window_end", "vol_1m_bps", "quote_spread"}
_ONCE = {"f", "entry", "stop", "target", "fill_quote", "g", "exit_time", "exit_price",
         "exit_quote", "close_quote"}  # fmt: skip


@dataclass
class Position:
    """A live order or position. Writes are checked: see `__setattr__`."""

    symbol: str
    case: CaseKey
    sigma: int
    limit: Decimal
    shares: int
    window_end: int
    vol_1m_bps: float
    quote_spread: Decimal  # of Q_i
    state: str = PENDING
    f: int | None = None
    entry: Decimal | None = None
    stop: Decimal | None = None
    target: Decimal | None = None
    fill_quote: Tick | None = None
    reason: str | None = None  # exit or cancel reason
    g: int | None = None  # CLOSING trigger time
    exit_time: int | None = None
    exit_price: Decimal | None = None
    exit_quote: Tick | None = None  # exit-reference quote
    close_quote: Tick | None = None  # q_X(close), imputed closes only
    low_quote: Tick | None = None  # lowest bid of the step 3c candidate set
    imputed: bool = False
    fees: Decimal = ZERO

    def __setattr__(self, name, value):
        if name in self.__dict__ and (
            name in _FIXED or (name in _ONCE and self.__dict__[name] is not None)
        ):
            raise AttributeError(f"a position's {name} cannot be changed once set")
        if name not in _POSITION_CHECKS:
            raise AttributeError(f"a position has no field {name}")
        _POSITION_CHECKS[name](value, f"a position's {name}")
        super().__setattr__(name, value)

    @property
    @exact
    def cost_basis(self) -> Decimal:
        return self.shares * (self.limit if self.state == PENDING else self.entry)

    @property
    def duration(self) -> int:
        """h_n (§5.1)."""
        return (self.g if self.imputed else self.exit_time) - self.f

    @exact
    def cost_parts(self) -> dict[str, Decimal]:
        """§4.3, in dollars: spread, fees and imputation gap, none overlapping."""

        def mid(tick: Tick) -> Decimal:
            return (tick.bid + tick.ask) / 2

        spread = (self.entry - mid(self.fill_quote)) + (mid(self.exit_quote) - self.exit_price)
        gap = mid(self.close_quote) - mid(self.exit_quote) if self.imputed else ZERO
        return {
            "spread": self.shares * spread,
            "fees": self.fees,
            "imputation_gap": self.shares * gap,
        }


@dataclass
class Account:
    """One strategy of one copy for one session."""

    positions: list[Position] = field(default_factory=list)
    realized: Decimal = field(default=ZERO, repr=False)  # gross
    fees: Decimal = field(default=ZERO, repr=False)  # unrounded
    halted: bool = False

    def __setattr__(self, name, value):
        if name in ("realized", "fees"):
            money(value, f"an account's {name}")
        elif name == "positions" and name in self.__dict__:
            raise AttributeError("an account's position list cannot be replaced")
        super().__setattr__(name, value)

    def live(self) -> list[Position]:
        return [p for p in self.positions if p.state in LIVE]

    @exact
    def net_pnl(self) -> Decimal:
        """The day's result: daily fees are summed and rounded up to the cent."""
        return self.realized - ceil_cent(self.fees)


@dataclass(frozen=True)
class Copy:
    """One simulation copy. `model` sets the cutoff C = Φ_model (None: C = infinity)."""

    name: str
    model: str | None
    strategies: tuple[Strategy, ...]


def model_copy(
    model: str,
    no_news: Threshold | None,
    news: Threshold | None,
    momentum: Threshold | None,
) -> Copy:
    strategies = (
        ModelStrategy(model, False, no_news),
        ModelStrategy(model, True, news),
        Momentum(momentum),
    )
    return Copy(model, model, strategies)


def replay_copy(model: str, no_news: Threshold | None, momentum: Threshold | None) -> Copy:
    """A copy for replay, which has no news and so no news strategy (§1.5)."""
    return Copy(model, model, (ModelStrategy(model, False, no_news), Momentum(momentum)))


@dataclass
class Result:
    accounts: dict[tuple[str, str, date], Account] = field(repr=False)
    freezes: dict[str, int]  # Φ_m
    status: dict[str, str]
    decisions: dict[CaseKey, dict[tuple[str, str], float]] = field(repr=False)
    telemetry: list[tuple[int, str, str, bool]] = field(repr=False)  # x, model, class, eligible
    active_at: dict[int, tuple[str, ...]] = field(repr=False)  # snapshot time -> models
    # sigma of the cases in support and not an outage
    sigmas: dict[tuple[date, str], list[int]] = field(repr=False)

    def cutoff(self, model: str | None) -> float:
        return self.freezes.get(model, math.inf)

    def positions(self, copy: str, strategy: str) -> list[Position]:
        keys = sorted(k for k in self.accounts if k[:2] == (copy, strategy))
        return [p for k in keys for p in self.accounts[k].positions]

    def completed(self, copy: str, strategy: str) -> list[Position]:
        return [p for p in self.positions(copy, strategy) if p.state == CLOSED]

    def matched(self, copy: str, strategy: str) -> list[Completed]:
        """The completed trades of one strategy, as B2 takes them (§5.3)."""
        return [
            Completed(p.case[0], p.symbol, p.f, p.duration) for p in self.completed(copy, strategy)
        ]

    def counts(self) -> dict[tuple[str, str], Counter]:
        """Counts only: safe to expose before the run (§6.2). Exits are deliberately not
        split by reason, because stop or target counts are trade outcomes (§12).
        """
        out: dict[tuple[str, str], Counter] = {}
        for (copy, strategy, _), account in self.accounts.items():
            tally = out.setdefault((copy, strategy), Counter())
            tally["halted_days"] += account.halted
            for p in account.positions:
                if p.state == CANCELLED:
                    tally[f"cancelled:{p.reason}"] += 1
                else:
                    tally[p.state.lower()] += 1
                    tally["imputed"] += p.imputed
        return out


class Simulator:
    def __init__(
        self,
        *,
        sessions: Sequence[Session],
        ticks: Iterable[Tick],  # execution feed X, in API order within a timestamp
        cases: Iterable[Case],
        answers: Iterable[Answer],
        copies: Sequence[Copy],
        costs: Costs,
        models: Mapping[str, str] | Sequence[str] = (),  # in panel order
        replay: bool = False,
        news_entitled: bool = True,
    ):
        self.sessions = sorted(sessions, key=lambda s: s.date)
        self._by_date = {s.date: s for s in self.sessions}
        self.copies = tuple(copies)
        if replay and any(getattr(s, "news", False) for c in self.copies for s in c.strategies):
            raise ValueError("replay runs no news strategy (§1.5): use `replay_copy`")
        self.costs = costs
        self.replay = replay
        self.news_entitled = news_entitled
        status = models if isinstance(models, Mapping) else dict.fromkeys(models, ACTIVE)
        self.status: dict[str, str] = dict(status)
        self.freezes: dict[str, int] = {}
        self._deferred: dict[str, int] = {}

        self.accounts: dict[tuple[str, str, date], Account] = {}
        self._book: dict[str, Tick] = {}  # q_X: the in-force quote per symbol
        self._live: dict[str, list[tuple[Position, Account]]] = {}
        self._exited: set[int] = set()  # id(account) with an exit at the current x
        self.decisions: dict[CaseKey, dict[tuple[str, str], float]] = {}
        self.telemetry: list[tuple[int, str, str, bool]] = []
        self.active_at: dict[int, tuple[str, ...]] = {}
        self.sigmas: dict[tuple[date, str], list[int]] = {}

        self._cases: set[CaseKey] = set()
        self._dispatched: dict[CaseKey, Case] = {}  # cases step 6 computes and dispatches
        self._snapshots: dict[int, list[Case]] = {}
        self._submissions: dict[int, list[Case]] = {}
        for case in cases:
            self._add_case(case)
        self._ticks: dict[int, list[Tick]] = {}
        for tick in ticks:
            self._ticks.setdefault(tick.t, []).append(tick)
        self._answers: dict[int, list[Answer]] = {}
        for answer in answers:
            if answer.received < answer.sent:
                raise ValueError("an answer cannot be received before its call was sent")
            self._answers.setdefault(answer.received, []).append(answer)

        self._taus = {s.tau(i) for s in self.sessions for i in s.bars}  # step 4: every bar
        # Scheduled eligible snapshot times, whether or not a record is written (rule C3).
        self._kappas = sorted(s.kappa(i) for s in self.sessions for i in s.eligible_bars)
        self._flats = {s.flat for s in self.sessions}
        self._closes = {s.close for s in self.sessions}
        self._close_times = [s.close for s in self.sessions]

        self._time_exits: dict[int, list[tuple[Position, Account]]] = {}
        self._window_ends: dict[int, list[Position]] = {}
        self._queue: list[int] = []
        self._queued: set[int] = set()
        for times in (
            self._ticks,
            self._answers,
            self._taus,
            self._kappas,
            self._flats,
            self._closes,
            self._snapshots,
            self._submissions,
        ):
            for x in times:
                self._schedule(x)

    def _add_case(self, case: Case) -> None:
        session = self._by_date[case.session]
        if case.i not in session.eligible_bars:
            raise ValueError(f"bar {case.i} is not eligible (§1.4)")
        if case.key in self._cases:
            raise ValueError("duplicate case")
        self._cases.add(case.key)
        if not (case.computed or self.replay):
            return  # nothing computed or dispatched: an outage
        tau, quote = session.tau(case.i), case.quote
        if case.decidable and not (
            quote is not None
            and quote.valid
            and quote.symbol == case.symbol
            and quote.t <= tau
            and is_fresh(tau, quote.t)
            and quote.ask > quote.bid
            and (self.replay or quote.received is None or quote.received <= session.kappa(case.i))
            and case.vol_1m_bps is not None
        ):
            raise ValueError("a decidable case needs a usable snapshot quote and volatility")
        self._dispatched[case.key] = case
        self._snapshots.setdefault(session.kappa(case.i), []).append(case)
        self._submissions.setdefault(session.sigma(case.i), []).append(case)

    def in_support(self, case: Case) -> bool:
        """Decided once, at kappa: decidable and news-covered (§1.7)."""
        if self.replay:
            return case.decidable
        news_ok = case.news_covered or not self.news_entitled
        return case.computed and case.decidable and news_ok

    def outage(self, case: Case) -> bool:
        """Fixed at sigma: the record's commit had not returned before it (rule C8.5)."""
        if self.replay:
            return False
        sigma = self._by_date[case.session].sigma(case.i)
        return not case.computed or case.written_at is None or case.written_at >= sigma

    def account(self, copy: str, strategy: str, day: date) -> Account:
        return self.accounts.setdefault((copy, strategy, day), Account())

    def _schedule(self, x: int) -> None:
        if x not in self._queued:
            self._queued.add(x)
            heapq.heappush(self._queue, x)

    @exact
    def run(self, until: int | None = None) -> Result:
        """Process every timestamp in increasing order (up to `until`, inclusive)."""
        while self._queue and (until is None or self._queue[0] <= until):
            self._process(heapq.heappop(self._queue))
        return Result(
            self.accounts,
            self.freezes,
            self.status,
            self.decisions,
            self.telemetry,
            self.active_at,
            self.sigmas,
        )

    def _process(self, x: int) -> None:
        self._exited = set()
        self._step1_freezes_and_answers(x)
        for tick in self._ticks.get(x, ()):
            self._step2_quote(x, tick)
        self._step3_scheduled(x)
        self._step4_daily_loss(x)
        self._step5_window_ends(x)
        self._step6_snapshots(x)
        self._step7_submissions(x)

    # --- step 1 ----------------------------------------------------------------------

    def _step1_freezes_and_answers(self, x: int) -> None:
        for model, when in list(self._deferred.items()):
            if when == x:
                del self._deferred[model]
                if self.status.get(model) == ACTIVE:
                    self._freeze(model, x)
        for answer in sorted(self._answers.get(x, ()), key=lambda a: a.order):
            self._receive(x, answer)

    def _eligible(self, answer: Answer) -> bool:
        """Step 1.1 (a)-(e). A receipt at exactly kappa precedes that timestamp's dispatch
        (step 1 before step 6), so it is ineligible; one at exactly sigma is eligible.
        """
        if not 0 <= answer.received - answer.sent <= LATENCY_LIMIT:
            return False
        if not answer.is_price:
            return True
        case = self._dispatched.get(answer.case)
        if case is None:
            return False
        if answer.variant != NO_NEWS and (self.replay or not case.news_bar):
            return False  # no with-news call was dispatched for this case
        day, i, _ = answer.case
        session = self._by_date[day]
        kappa = session.kappa(i)
        return (
            answer.model in self.active_at.get(kappa, ())  # step 6 dispatched this model
            and kappa <= answer.sent <= kappa + SEND_LIMIT
            and kappa < answer.received <= session.sigma(i)
        )

    def _receive(self, x: int, answer: Answer) -> None:
        eligible = self._eligible(answer)  # decided first, never changed by the class
        model = answer.model
        self.telemetry.append((x, model, answer.kind, eligible))
        if answer.kind == MISMATCH and self.status.get(model) == ACTIVE:
            if eligible:
                self._freeze(model, x)
            else:
                after = bisect_right(self._kappas, x)
                if after < len(self._kappas):
                    when = min(self._kappas[after], self._deferred.get(model, math.inf))
                    self._deferred[model] = when  # its kappa is already queued
        if (
            eligible
            and answer.is_price
            and answer.kind == MATCH
            and answer.score is not None
            and math.isfinite(answer.score)
            and self.status.get(model) == ACTIVE
        ):
            self.decisions.setdefault(answer.case, {})[(model, answer.variant)] = answer.score

    def _freeze(self, model: str, x: int) -> None:
        self.status[model] = FROZEN
        self.freezes[model] = x  # only ever set while active, so it never moves
        self._deferred.pop(model, None)
        frozen = {c.name for c in self.copies if c.model == model}
        for (copy, _, _), account in self.accounts.items():
            if copy in frozen:
                self._cancel_pending(account, "freeze")

    # --- step 2 ----------------------------------------------------------------------

    def _step2_quote(self, x: int, tick: Tick) -> None:
        if not tick.valid:  # 2a: the book is not changed
            return
        self._book[tick.symbol] = tick
        live = self._live.get(tick.symbol)
        if not live:
            return
        for position, _ in live:  # the candidate set of step 3c: updates with f < t
            held = position.state in (OPEN, CLOSING)
            if held and position.f < tick.t and tick.bid < position.low_quote.bid:
                position.low_quote = tick
        for position, account in live:  # 2b
            if position.state == CLOSING:
                self._close(position, account, x, tick.bid, tick)
        for position, account in live:  # 2c
            if position.state != OPEN:
                continue
            if tick.bid <= position.stop:
                position.reason = "stop"
                self._close(position, account, x, tick.bid, tick)
            elif tick.bid >= position.target:
                position.reason = "target"
                self._close(position, account, x, position.target, tick)
        for position, account in live:  # 2d
            if position.state == PENDING and position.sigma <= x and tick.ask <= position.limit:
                self._fill(position, account, x, tick)
        self._live[tick.symbol] = [(p, a) for p, a in live if p.state in LIVE]

    def _fill(self, position: Position, account: Account, x: int, tick: Tick) -> None:
        price = tick.ask
        # Rule C5: the volatility term is float64, left to right, and is converted once.
        # This is the only float-to-money conversion.
        v = float(position.vol_1m_bps)
        vt = 1.5 * (math.sqrt(5.0) * v / 10000.0) * float(price)
        distance = max(Decimal(repr(vt)), 2 * position.quote_spread, MIN_DISTANCE)  # §4.2
        position.state = OPEN
        position.f = x
        position.entry = price
        # Rounded once, from the exact P_e -/+ D; they stay Decimal.
        position.stop = floor_cent(max(price - distance, CENT))
        position.target = ceil_cent(price + distance)
        position.fill_quote = position.low_quote = tick
        fee = self.costs.buy_fees(position.shares)
        position.fees += fee
        account.fees += fee
        self._time_exits.setdefault(x + TIME_EXIT, []).append((position, account))
        self._schedule(x + TIME_EXIT)

    def _close(
        self, position: Position, account: Account, x: int, price: Decimal, reference: Tick
    ) -> None:
        position.state = CLOSED
        position.exit_time = x
        position.exit_price = price
        position.exit_quote = reference
        proceeds = position.shares * price  # also on an imputed close (rule C4)
        fee = self.costs.sell_fees(position.case[0], position.shares, proceeds)
        position.fees += fee
        account.fees += fee
        account.realized += position.shares * (price - position.entry)
        self._exited.add(id(account))

    # --- step 3 ----------------------------------------------------------------------

    def _fresh(self, symbol: str, x: int) -> Tick | None:
        tick = self._book.get(symbol)
        return tick if tick is not None and is_fresh(x, tick.t) else None

    def _exit_if_fresh(self, position: Position, account: Account, x: int) -> None:
        tick = self._fresh(position.symbol, x)
        if tick is not None:
            self._close(position, account, x, tick.bid, tick)

    def _start_closing(self, position: Position, x: int, reason: str) -> None:
        if position.state == OPEN:  # an already CLOSING position keeps its first reason
            position.state, position.reason, position.g = CLOSING, reason, x

    def _holdings(self) -> list[tuple[Position, Account]]:
        return [pair for live in self._live.values() for pair in live if pair[0].state in LIVE]

    def _step3_scheduled(self, x: int) -> None:
        for position, account in self._time_exits.pop(x, ()):  # 3a
            if position.state in (OPEN, CLOSING):
                self._start_closing(position, x, "time")
                self._exit_if_fresh(position, account, x)
        if x in self._flats:  # 3b
            for position, account in self._holdings():
                if position.state in (OPEN, CLOSING):
                    self._start_closing(position, x, "flat")
                    self._exit_if_fresh(position, account, x)
        if x in self._closes:  # 3c
            for position, account in self._holdings():
                if position.state == PENDING:
                    position.state, position.reason = CANCELLED, "session_close"
                elif position.state in (OPEN, CLOSING):
                    self._start_closing(position, x, "close")  # F normally precedes this
                    position.imputed = True
                    position.close_quote = self._book[position.symbol]
                    low = position.low_quote
                    self._close(position, account, x, low.bid, low)
            self._live.clear()

    # --- step 4 ----------------------------------------------------------------------

    def _day(self, x: int) -> date | None:
        """The session that `x` belongs to: the first one not yet closed."""
        i = bisect_left(self._close_times, x)
        return self.sessions[i].date if i < len(self.sessions) else None

    @exact
    def day_pnl(self, account: Account, x: int) -> Decimal:
        total = account.realized - account.fees
        for p in account.positions:
            if p.state not in (OPEN, CLOSING):
                continue
            tick = self._fresh(p.symbol, x)
            mark = tick.bid if tick else min(p.stop, self._book[p.symbol].bid)
            total += p.shares * (mark - p.entry)
        return total

    def _step4_daily_loss(self, x: int) -> None:
        """Rule C2: per account, at every bar's tau, and at that account's own exits."""
        day, at_tau = self._day(x), x in self._taus
        if not (at_tau or self._exited):
            return
        for (_, _, session), account in self.accounts.items():
            if session != day or account.halted:
                continue
            if not (at_tau or id(account) in self._exited):
                continue
            if self.day_pnl(account, x) > -DAILY_LOSS_LIMIT:  # halt at <= -1,000 exactly
                continue
            account.halted = True
            self._cancel_pending(account, "halt")
            for p in account.positions:
                self._start_closing(p, x, "halt")
                if p.state == CLOSING:
                    self._exit_if_fresh(p, account, x)

    # --- steps 5-7 -------------------------------------------------------------------

    def _cancel_pending(self, account: Account, reason: str) -> None:
        for p in account.positions:
            if p.state == PENDING:
                p.state, p.reason = CANCELLED, reason

    def _step5_window_ends(self, x: int) -> None:
        for position in self._window_ends.pop(x, ()):
            if position.state == PENDING:
                position.state, position.reason = CANCELLED, "unfilled"

    def _step6_snapshots(self, x: int) -> None:
        cases = self._snapshots.get(x)
        if not cases:
            return
        self.active_at[x] = tuple(m for m, s in self.status.items() if s == ACTIVE)

    def _step7_submissions(self, x: int) -> None:
        cases = [
            c for c in self._submissions.get(x, ()) if self.in_support(c) and not self.outage(c)
        ]
        for case in sorted(cases, key=lambda c: c.symbol):
            self.sigmas.setdefault((case.session, case.symbol), []).append(x)
        for copy in self.copies:
            if x >= self.freezes.get(copy.model, math.inf):
                continue
            for strategy in copy.strategies:
                if strategy.threshold is None:
                    continue
                signals = []
                for case in cases:
                    score = strategy.score(case, self.decisions.get(case.key, {}))
                    if score is not None and strategy.threshold.signals(score):
                        signals.append((-score, case.symbol, case))
                for _, _, case in sorted(signals, key=lambda s: s[:2]):
                    self._submit(x, self.account(copy.name, strategy.name, case.session), case)

    def _submit(self, x: int, account: Account, case: Case) -> None:
        held = account.live()
        if account.halted or any(p.symbol == case.symbol for p in held):
            return
        limit = case.quote.ask
        shares = shares_for(limit)
        if shares == 0:
            return
        exposure = sum(p.cost_basis for p in held) + shares * limit
        if len(held) + 1 > MAX_POSITIONS or exposure > MAX_EXPOSURE:
            return
        window_end = self._by_date[case.session].tau(case.i) + ENTRY_WINDOW
        position = Position(
            case.symbol,
            case.key,
            x,
            limit,
            shares,
            window_end,
            case.vol_1m_bps,
            case.quote.ask - case.quote.bid,
        )
        account.positions.append(position)
        self._live.setdefault(case.symbol, []).append((position, account))
        self._window_ends.setdefault(window_end, []).append(position)
        self._schedule(window_end)
        tick = self._fresh(case.symbol, x)
        if tick is not None and tick.ask <= limit:
            self._fill(position, account, x, tick)
