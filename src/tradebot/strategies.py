"""The strategies that run inside the §4.1 procedure (§5.1, §5.4), the threshold rule
(§6.1), the B1 buy-and-hold benchmark (§5.2), the B2 random-entry baseline (§5.3) and
B4's frozen scores (§5.5).
"""

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Protocol

import numpy as np

from tradebot.costs import (
    CENT,
    ROUNDING,
    TAF_MAX,
    TAF_PER_SHARE,
    ZERO,
    Costs,
    ceil_cent,
    exact,
    money,
    size,
)
from tradebot.sessions import is_fresh
from tradebot.support import QuoteBook

NO_NEWS, WITH_NEWS = "no_news", "news"  # price-call variants

EQUITY = Decimal(100_000)  # §0: per strategy, reset every session
POSITION_CAP = EQUITY * Decimal("0.02")  # D-0006
MAX_POSITIONS = 5
MAX_EXPOSURE = EQUITY * Decimal("0.10")
B2_SEED = 20261202
B2_ACCEPTED = 1000
B2_TRIES = 10_000


@exact
def shares_for(price: Decimal) -> int:
    return int(Decimal("2000") // money(price, "a price"))  # the exact integer part


@dataclass(frozen=True)
class Threshold:
    theta: float
    strict: bool  # True: score > theta. False: score >= theta.

    def signals(self, score: float) -> bool:
        return score > self.theta if self.strict else score >= self.theta


def choose_threshold(scores: Sequence[float], q: float = 0.01) -> Threshold | None:
    """§6.1 steps 1-5. None means degenerate. The 1,000-score minimum is the caller's.

    Scores and theta are float64, as in the plan. Shares are exact rationals, so no
    rounding can create or hide a tie.
    """
    values = np.asarray(scores, dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("calibration scores must be finite")
    theta = float(np.quantile(values, 1 - q, method="higher"))
    at_least = Fraction(int(np.count_nonzero(values >= theta)), values.size)
    above = Fraction(int(np.count_nonzero(values > theta)), values.size)
    target = Fraction(repr(float(q)))
    if above == 0:
        return None if at_least > 10 * target else Threshold(theta, strict=False)

    def distance(share: Fraction) -> Fraction:
        """Orders shares exactly as |ln(share / q)| does: |ln y| = ln(max(y, 1/y))."""
        return max(share / target, target / share)

    return Threshold(theta, strict=distance(above) <= distance(at_least))  # a tie: ">"


class CaseInputs(Protocol):
    news_bar: bool
    vol_1m_bps: float | None
    ret_15m_bps: float | None


class Strategy(Protocol):
    name: str
    threshold: Threshold | None  # None: not tested or not computable, so it never signals

    def score(self, case: CaseInputs, decisions: Mapping[tuple[str, str], float]) -> float | None:
        """`decisions` holds the recorded (model, variant) scores of this case."""


@dataclass(frozen=True)
class ModelStrategy:
    model: str
    news: bool
    threshold: Threshold | None

    @property
    def name(self) -> str:
        return f"{self.model}:{WITH_NEWS if self.news else NO_NEWS}"

    def score(self, case, decisions):
        news_bar = self.news and (
            case.news_bar if getattr(case, "news_models", None) is None
            else case.is_news_bar(self.model)
        )  # fmt: skip
        variant = WITH_NEWS if news_bar else NO_NEWS
        return decisions.get((self.model, variant))


@dataclass(frozen=True)
class Momentum:
    """B3 (§5.4)."""

    threshold: Threshold | None
    name: str = "B3"

    def score(self, case, decisions):
        if case.ret_15m_bps is None or not case.vol_1m_bps:
            return None
        return case.ret_15m_bps / (case.vol_1m_bps * math.sqrt(15))


@dataclass(frozen=True)
class Scored:
    """A strategy whose scores are computed before the simulation (B4, §5.5)."""

    name: str
    threshold: Threshold | None
    scores: Mapping = field(repr=False)  # case key -> score

    def score(self, case, decisions):
        return self.scores.get(case.key)


# --- B1 -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Hold:
    """B1's quotes for one (session, symbol): `e_0`, `a_0`, `e_1`, `b_1` of §5.2."""

    e0: int
    a0: Decimal
    e1: int
    b1: Decimal


def b1_hold(ticks: Sequence, start: int, flat: int) -> Hold | None:
    """From one symbol's valid execution quotes of the session, in time then API order.
    `start` is sigma_30. e_0 and e_1 are the QUOTES' times, as §5.2 words them: the quote
    in force at the instant if it is fresh there, else the first update after it. None if a
    quote is missing or H_d <= 0.
    """
    times = [q.t for q in ticks]

    def first(instant: int):
        n = bisect_right(times, instant)
        if n and is_fresh(instant, times[n - 1]):
            return ticks[n - 1]
        return ticks[n] if n < len(ticks) else None

    buy, sell = first(start), first(flat)
    if buy is None or sell is None or sell.t <= buy.t:
        return None
    return Hold(buy.t, buy.ask, sell.t, sell.bid)


def b1_daily(
    trades: Sequence[tuple[str, int, Decimal, int]],  # Z's day: (symbol, N, P_e, h in ns)
    holds: Mapping[str, Hold | None],
    day: date,
    costs: Costs,
) -> tuple[Decimal, tuple[str, ...]]:
    """B1's P&L for one session and the symbols flagged as contributing 0 (§5.2). The whole
    computation is a listed rounding region of rule C5. P&L: never printed or logged."""
    flagged = tuple(sorted({s for s, *_ in trades if holds.get(s) is None}))
    with localcontext(ROUNDING):
        gross = fees = ZERO
        seconds = Decimal(1_000_000_000)
        for symbol in sorted({s for s, *_ in trades}):
            hold = holds.get(symbol)
            if hold is None:
                continue
            held = Decimal(hold.e1 - hold.e0) / seconds
            amount = sum(
                (n * price * (Decimal(h) / seconds) for s, n, price, h in trades if s == symbol),
                ZERO,
            ) / held  # fmt: skip
            ratio = hold.b1 / hold.a0
            shares = amount / hold.a0
            sec = max(r for r in costs.sec_rates if r[0] <= day)[1]
            gross += amount * (ratio - 1)
            fees += amount * ratio * sec + min(shares * TAF_PER_SHARE, TAF_MAX)
            fees += 2 * shares * costs.cat_per_share
        total = gross - fees.quantize(CENT, rounding=ROUND_CEILING)
        return total.quantize(CENT, rounding=ROUND_HALF_EVEN), flagged


# --- B2 -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Completed:
    """One completed trade of the matched strategy Z."""

    session: date
    symbol: str
    f: int
    h: int  # duration in ns (§5.1)


@dataclass(frozen=True, slots=True)
class RandomTrade:
    session: date
    symbol: str
    entry: int
    exit: int
    shares: int
    ask: Decimal
    bid: Decimal

    def __post_init__(self):
        size(self.shares)
        money(self.ask, "an entry price")
        money(self.bid, "an exit price")


@dataclass(frozen=True)
class B2Result:
    accepted: int
    tried: int
    # session -> mean over accepted replicates. P&L: never printed or logged (§6.2).
    daily: dict[date, Decimal] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        for value in self.daily.values():
            money(value, "a day's P&L")

    @property
    def computable(self) -> bool:
        return self.accepted > 0


def b2_candidates(
    trade: Completed,
    sigmas: Mapping[tuple[date, str], Sequence[int]],
    flats: Mapping[date, int],
    cutoff: float,
) -> list[int]:
    """`sigmas` holds the submission times of the in-support cases of (session, symbol)."""
    times = sorted(sigmas.get((trade.session, trade.symbol), ()))
    before_cutoff = times[: bisect_left(times, cutoff)]  # sigma < C
    return [s for s in before_cutoff if s + trade.h <= flats[trade.session]]


def _fits(held: Sequence[RandomTrade], new: RandomTrade) -> bool:
    """§5.3 (c) over the closed interval of the new position, against the same session."""
    overlapping = [p for p in held if p.entry <= new.exit and new.entry <= p.exit]
    if any(p.symbol == new.symbol for p in overlapping):
        return False
    # The count and the cost only rise at an entry, so those instants are enough.
    for instant in [new.entry] + [p.entry for p in overlapping if p.entry > new.entry]:
        open_then = [p for p in overlapping if p.entry <= instant <= p.exit]
        cost = new.shares * new.ask + sum(p.shares * p.ask for p in open_then)
        if len(open_then) + 1 > MAX_POSITIONS or cost > MAX_EXPOSURE:
            return False
    return True


@exact
def b2_replicate(
    trades: Sequence[Completed],
    candidates: Sequence[Sequence[int]],
    book: QuoteBook,
    rng,
) -> list[RandomTrade] | None:
    """One replicate over `trades`, already in (session, f, symbol) order. None: discarded."""
    held: list[RandomTrade] = []
    for trade, options in zip(trades, candidates, strict=True):
        for index in rng.permutation(len(options)):
            entry = options[int(index)]
            exit_ = entry + trade.h
            buy = book.fresh_at(trade.symbol, entry)  # (a)
            sell = book.fresh_at(trade.symbol, exit_)  # (b)
            if buy is None or sell is None or shares_for(buy.ask) < 1:
                continue
            shares = shares_for(buy.ask)
            new = RandomTrade(trade.session, trade.symbol, entry, exit_, shares, buy.ask, sell.bid)
            if _fits([p for p in held if p.session == new.session], new):
                held.append(new)
                break
        else:
            return None
    return held


@exact
def daily_pnl(trades: Sequence[RandomTrade], costs: Costs) -> dict[date, Decimal]:
    gross: dict[date, Decimal] = {}
    fees: dict[date, Decimal] = {}
    for t in trades:
        gross[t.session] = gross.get(t.session, ZERO) + t.shares * (t.bid - t.ask)
        proceeds = t.shares * t.bid
        fee = costs.buy_fees(t.shares) + costs.sell_fees(t.session, t.shares, proceeds)
        fees[t.session] = fees.get(t.session, ZERO) + fee
    return {day: gross[day] - ceil_cent(fees[day]) for day in gross}


@exact
def run_b2(
    trades: Sequence[Completed],
    sigmas: Mapping[tuple[date, str], Sequence[int]],
    flats: Mapping[date, int],
    cutoff: float,
    book: QuoteBook,
    costs: Costs,
    *,
    wanted: int = B2_ACCEPTED,
    max_tries: int = B2_TRIES,
    accept: Callable[[Sequence[RandomTrade]], None] | None = None,
) -> B2Result:
    """Replicates are r = 1, 2, ... with default_rng(20261202 + r) (rule C1). A discarded
    replicate still uses up its r. `wanted` and `max_tries` may only be lowered (for
    tests): 1,000 and 10,000 are the plan's hard maximums.
    """
    if not (0 < wanted <= B2_ACCEPTED and 0 < max_tries <= B2_TRIES):
        raise ValueError(f"at most {B2_ACCEPTED} accepted and {B2_TRIES} tried (rule C1)")
    ordered = sorted(trades, key=lambda t: (t.session, t.f, t.symbol))
    candidates = [b2_candidates(t, sigmas, flats, cutoff) for t in ordered]
    totals: dict[date, Decimal] = {t.session: ZERO for t in ordered}
    accepted = tried = 0
    while accepted < wanted and tried < max_tries:
        tried += 1  # this is r
        rng = np.random.default_rng(B2_SEED + tried)
        replicate = b2_replicate(ordered, candidates, book, rng)
        if replicate is None:
            continue
        accepted += 1
        if accept is not None:
            accept(replicate)
        for day, pnl in daily_pnl(replicate, costs).items():
            totals[day] += pnl
    with localcontext(ROUNDING):  # the B2 mean is a listed rounding point (rule C5)
        daily = {day: total / accepted for day, total in totals.items()} if accepted else {}
    return B2Result(accepted, tried, daily)
