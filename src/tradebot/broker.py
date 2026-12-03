"""NOT PART OF THE PRE-REGISTERED PLAN. Bar-based fills were not selected (plan §4.5,
D-0022). Only T-0002's `tradebot replay` harness uses this module; no evaluation, shadow
or test-plan code may. Fills, exits and limits of the plan are in `simulator.py`.

Brokers. Only the fake exists: there is no real broker in this task.

Fill rules of the fake, from 1-minute bars and deliberately pessimistic:
- Nothing fills from a bar that started before the order was submitted: its range may
  have traded before the order existed. A buy limit lives for the first bar starting at
  or after submission (normally the second minute after the decision). It fills, at the
  limit price, if that bar opens at or below the limit or trades below it, else expires.
- On the entry bar only the stop can fill (we cannot know whether the high came after entry).
- Later bars: the stop is checked first, so if stop and target are both inside one bar the
  stop fills. The target fills at its price.
- On any bar, a stop reached by a bar that opened below it fills at the open.
- Time exit 5 minutes after the decision's bar close, at that bar's close; if that bar is
  missing, at the open of the next bar seen.
- Nothing is held past the session: exit at the last close seen.
Spread and fees are not applied here; the cost model belongs to the evaluation plan.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol

from tradebot.market import BAR, SESSION_CLOSE, Bar, et_time, session_date

TIME_EXIT = timedelta(minutes=5)  # D-0005


@dataclass(frozen=True)
class Order:
    """A long-only limit entry with its exits. Distances are fractions of the entry price."""

    symbol: str
    quantity: int
    limit_price: float
    stop_loss_frac: float
    take_profit_frac: float
    decided_at: datetime  # close of the bar that was decided on
    submitted_at: datetime  # when the order could first trade

    @property
    def first_bar(self) -> datetime:
        """Start of the first whole minute at or after submission."""
        minute = self.submitted_at.replace(second=0, microsecond=0)
        return minute if minute == self.submitted_at else minute + BAR


@dataclass(frozen=True)
class Trade:
    symbol: str
    quantity: int
    decided_at: datetime
    entry_ts: datetime
    entry_price: float
    exit_ts: datetime
    exit_price: float
    exit_reason: str  # stop | target | time | session_end | end_of_data


@dataclass(frozen=True)
class _Position:
    order: Order
    entry_ts: datetime
    last: Bar


class Broker(Protocol):
    def is_busy(self, symbol: str) -> bool: ...

    def submit(self, order: Order) -> None: ...

    def cancel(self, symbol: str) -> None: ...

    def on_bar(self, bar: Bar) -> list[Trade]: ...

    def close_all(self, reason: str) -> list[Trade]: ...


class FakeBroker:
    def __init__(self):
        self._orders: dict[str, Order] = {}
        self._positions: dict[str, _Position] = {}

    def is_busy(self, symbol: str) -> bool:
        return symbol in self._orders or symbol in self._positions

    def submit(self, order: Order) -> None:
        if order.quantity <= 0 or order.limit_price <= 0:
            raise ValueError("long-only orders need a positive quantity and price")
        if not (0 < order.stop_loss_frac < 1 and order.take_profit_frac > 0):
            raise ValueError("every entry needs a stop-loss and a take-profit")
        if order.submitted_at < order.decided_at:
            raise ValueError("an order cannot be submitted before it was decided")
        if self.is_busy(order.symbol):
            raise ValueError("an order or position is already open for this symbol")
        self._orders[order.symbol] = order

    def cancel(self, symbol: str) -> None:
        """Cancel an unfilled entry. An open position keeps its exits."""
        self._orders.pop(symbol, None)

    def on_bar(self, bar: Bar) -> list[Trade]:
        """Process a completed bar. Call it before deciding at that bar's close."""
        position = self._positions.get(bar.symbol)
        if position is not None:
            if session_date(position.entry_ts) != session_date(bar.ts):
                return [self._close(position, position.last, position.last.close, "session_end")]
            return self._advance(replace(position, last=bar), bar, entry_bar=False)
        order = self._orders.get(bar.symbol)
        if order is None or bar.ts < order.submitted_at:
            return []  # still waiting for a bar that began with the order resting
        del self._orders[bar.symbol]
        limit = order.limit_price
        if bar.ts != order.first_bar or not (bar.open <= limit or bar.low < limit):
            return []  # expired
        return self._advance(_Position(order, bar.ts, bar), bar, entry_bar=True)

    def close_all(self, reason: str) -> list[Trade]:
        self._orders.clear()
        held = list(self._positions.values())
        return [self._close(p, p.last, p.last.close, reason) for p in held]

    def _advance(self, position: _Position, bar: Bar, entry_bar: bool) -> list[Trade]:
        order = position.order
        self._positions[bar.symbol] = position
        stop = order.limit_price * (1 - order.stop_loss_frac)
        target = order.limit_price * (1 + order.take_profit_frac)
        deadline = order.decided_at + TIME_EXIT
        if bar.closes_at > deadline:  # the deadline bar was missing
            return [self._close(position, bar, bar.open, "time", at=bar.ts)]
        if bar.low <= stop:  # checked before the target: stop first
            return [self._close(position, bar, min(stop, bar.open), "stop")]
        if not entry_bar and bar.high >= target:
            return [self._close(position, bar, target, "target")]
        if bar.closes_at >= deadline:
            return [self._close(position, bar, bar.close, "time")]
        if et_time(bar.closes_at) >= SESSION_CLOSE:
            return [self._close(position, bar, bar.close, "session_end")]
        return []

    def _close(
        self,
        position: _Position,
        bar: Bar,
        price: float,
        reason: str,
        at: datetime | None = None,
    ) -> Trade:
        order = position.order
        del self._positions[order.symbol]
        return Trade(
            symbol=order.symbol,
            quantity=order.quantity,
            decided_at=order.decided_at,
            entry_ts=position.entry_ts,
            entry_price=order.limit_price,
            exit_ts=at or bar.closes_at,
            exit_price=price,
            exit_reason=reason,
        )
