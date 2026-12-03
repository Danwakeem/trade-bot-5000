"""The strategies that run inside the §4.1 procedure (§5.1, §5.4), the threshold rule
(§6.1) and the B2 random-entry baseline (§5.3). B1 and B4 are not implemented here.
"""

import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

import numpy as np

from tradebot.costs import Costs, ceil_cent
from tradebot.support import QuoteBook

NO_NEWS, WITH_NEWS = "no_news", "news"  # price-call variants

EQUITY = 100_000.0  # §0: per strategy, reset every session
POSITION_CAP = 0.02 * EQUITY  # D-0006
MAX_POSITIONS = 5
MAX_EXPOSURE = 0.10 * EQUITY
B2_SEED = 20261202


def shares_for(price: float) -> int:
    return math.floor(POSITION_CAP / price)


@dataclass(frozen=True)
class Threshold:
    theta: float
    strict: bool  # True: score > theta. False: score >= theta.

    def signals(self, score: float) -> bool:
        return score > self.theta if self.strict else score >= self.theta


def choose_threshold(scores: Sequence[float], q: float = 0.01) -> Threshold | None:
    """§6.1 steps 1-5. None means degenerate. The 1,000-score minimum is the caller's."""
    values = np.asarray(scores, dtype=float)
    theta = float(np.quantile(values, 1 - q, method="higher"))
    at_least = float(np.mean(values >= theta))
    above = float(np.mean(values > theta))
    if above == 0:
        return None if at_least > 10 * q else Threshold(theta, strict=False)
    over, under = abs(math.log(above / q)), abs(math.log(at_least / q))
    strict = over < under or math.isclose(over, under)  # a tie goes to ">"
    return Threshold(theta, strict)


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
        variant = WITH_NEWS if self.news and case.news_bar else NO_NEWS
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


# --- B2 -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Completed:
    """One completed trade of the matched strategy Z."""

    session: date
    symbol: str
    f: int
    h: int  # duration in ns (§5.1)


@dataclass(frozen=True)
class RandomTrade:
    session: date
    symbol: str
    entry: int
    exit: int
    shares: int
    ask: float
    bid: float


@dataclass
class B2Result:
    accepted: int
    tried: int
    # session -> mean over accepted replicates. P&L: never printed or logged (§6.2).
    daily: dict[date, float] = field(default_factory=dict, repr=False)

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
        if len(open_then) + 1 > MAX_POSITIONS or cost > MAX_EXPOSURE + 1e-9:
            return False
    return True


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


def daily_pnl(trades: Sequence[RandomTrade], costs: Costs) -> dict[date, float]:
    gross: dict[date, float] = {}
    fees: dict[date, float] = {}
    for t in trades:
        gross[t.session] = gross.get(t.session, 0.0) + t.shares * (t.bid - t.ask)
        fee = costs.buy_fees(t.shares) + costs.sell_fees(t.session, t.shares, t.shares * t.bid)
        fees[t.session] = fees.get(t.session, 0.0) + fee
    return {day: gross[day] - ceil_cent(fees[day]) for day in gross}


def run_b2(
    trades: Sequence[Completed],
    sigmas: Mapping[tuple[date, str], Sequence[int]],
    flats: Mapping[date, int],
    cutoff: float,
    book: QuoteBook,
    costs: Costs,
    *,
    first_replicate: int,
    wanted: int = 1000,
    max_tries: int = 10_000,
) -> B2Result:
    """Replicate r uses default_rng(20261202 + r).

    The plan does not say whether r starts at 0 or 1, so the caller must: there is
    deliberately no default for `first_replicate`.
    """
    ordered = sorted(trades, key=lambda t: (t.session, t.f, t.symbol))
    candidates = [b2_candidates(t, sigmas, flats, cutoff) for t in ordered]
    totals: dict[date, float] = {t.session: 0.0 for t in ordered}
    accepted = tried = 0
    while accepted < wanted and tried < max_tries:
        rng = np.random.default_rng(B2_SEED + first_replicate + tried)
        tried += 1
        replicate = b2_replicate(ordered, candidates, book, rng)
        if replicate is None:
            continue
        accepted += 1
        for day, pnl in daily_pnl(replicate, costs).items():
            totals[day] += pnl
    daily = {day: total / accepted for day, total in totals.items()} if accepted else {}
    return B2Result(accepted, tried, daily)
