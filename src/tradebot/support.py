"""Quotes, the snapshot quote, support, execution coverage and sample days (plan §0, §1.7).

These tests use coverage only, never the direction of prices.
"""

from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from tradebot.costs import money
from tradebot.sessions import MINUTE, Session, et_ns, is_fresh


@dataclass(frozen=True, slots=True)
class Tick:
    """One quote update. `received` is None for historical data."""

    t: int
    symbol: str
    bid: Decimal
    ask: Decimal
    received: int | None = None

    def __post_init__(self):
        money(self.bid, "a quote's bid")
        money(self.ask, "a quote's ask")

    @property
    def valid(self) -> bool:
        # No precision limit: no quote is dropped for it. Inexact arithmetic stops the run.
        finite = self.bid.is_finite() and self.ask.is_finite()
        return finite and self.bid > 0 and self.ask >= self.bid


class QuoteBook:
    """`q_F(x)`: the last valid quote of one feed with t <= x. Ticks come in API order."""

    def __init__(self, ticks: Iterable[Tick]):
        self._times: dict[str, list[int]] = {}
        self._ticks: dict[str, list[Tick]] = {}
        for tick in sorted(ticks, key=lambda q: q.t):  # stable: API order within a timestamp
            if tick.valid:
                self._times.setdefault(tick.symbol, []).append(tick.t)
                self._ticks.setdefault(tick.symbol, []).append(tick)

    def at(self, symbol: str, x: int) -> Tick | None:
        i = bisect_right(self._times.get(symbol, []), x)
        return self._ticks[symbol][i - 1] if i else None

    def fresh_at(self, symbol: str, x: int) -> Tick | None:
        tick = self.at(symbol, x)
        return tick if tick is not None and is_fresh(x, tick.t) else None


def snapshot_quote(ticks: Iterable[Tick], symbol: str, tau: int, kappa: int) -> Tick | None:
    """`Q_i`: the last valid IEX quote with t <= tau that was received by kappa."""
    usable = (q for q in ticks if q.received is None or q.received <= kappa)
    return QuoteBook(q for q in usable if q.symbol == symbol).at(symbol, tau)


def decidable(
    tau: int,
    kappa: int,
    *,
    bar_exists: bool,
    bar_received: int | None,
    quote: Tick | None,
    features_defined: bool,
) -> bool:
    """§1.7 (a). `bar_received` is None in replay and history."""
    return (
        bar_exists
        and (bar_received is None or bar_received <= kappa)
        and quote is not None
        and quote.valid
        and quote.t <= tau
        and is_fresh(tau, quote.t)
        and quote.ask > quote.bid
        and features_defined
    )


def news_covered(session: Session, tau: int, connected: Sequence[tuple[int, int | None]]) -> bool:
    """§1.7 (c). Each interval runs from the subscription acknowledgement to the socket
    close or stream error (None: still connected).
    """
    start = max(et_ns(session.date, "08:55"), tau - 60 * MINUTE)
    return any(a <= start and (b is None or b > tau) for a, b in connected)


def execution_coverage(
    session: Session,
    symbols: Sequence[str],
    book: QuoteBook,
    pages_ok: Mapping[str, bool],
) -> bool:
    taus = [session.tau(i) for i in session.eligible_bars]
    for symbol in symbols:
        if not pages_ok.get(symbol, False):
            return False
        fresh = sum(book.fresh_at(symbol, tau) is not None for tau in taus)
        if fresh * 100 < 95 * len(taus) or book.fresh_at(symbol, session.flat) is None:
            return False
    return True


def sample_day(covered: bool, cases_in_support: int, eligible_cases: int) -> bool:
    return covered and eligible_cases > 0 and 2 * cases_in_support >= eligible_cases
