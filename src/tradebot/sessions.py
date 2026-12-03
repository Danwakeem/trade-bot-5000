"""The calendar and time conventions of the edge-test plan (§0, §1.4).

Every time in the simulator is an integer number of nanoseconds since the Unix epoch:
Alpaca stamps quotes in nanoseconds, and the plan orders and compares events exactly.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from tradebot.market import ET

SEC = 1_000_000_000
MS = 1_000_000
MINUTE = 60 * SEC
FRESH = 5 * SEC  # §0: a quote is fresh if x - t <= 5 s
FIRST_ELIGIBLE_BAR = 30

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def to_ns(instant: datetime) -> int:
    return (instant - _EPOCH) // timedelta(microseconds=1) * 1000


def et_ns(day: date, clock: str) -> int:
    """`clock` is New York "HH:MM[:SS[.fraction]]" on `day`."""
    whole, _, fraction = clock.partition(".")
    local = datetime.combine(day, time.fromisoformat(whole), ET)
    return to_ns(local) + int(fraction.ljust(9, "0")[:9] or 0)


def is_fresh(x: int, t: int) -> bool:
    return x - t <= FRESH


@dataclass(frozen=True)
class Session:
    date: date
    half: bool = False  # 13:00 close

    @property
    def open(self) -> int:
        return et_ns(self.date, "09:30")

    @property
    def close(self) -> int:
        return et_ns(self.date, "13:00" if self.half else "16:00")

    @property
    def flat(self) -> int:
        """The flat time F."""
        return et_ns(self.date, "12:55" if self.half else "15:55")

    @property
    def bars(self) -> range:
        return range(210 if self.half else 390)

    @property
    def eligible_bars(self) -> range:
        return range(FIRST_ELIGIBLE_BAR, (198 if self.half else 378) + 1)

    def tau(self, i: int) -> int:
        """Decision time: the close of bar `i`."""
        return self.open + (i + 1) * MINUTE

    def kappa(self, i: int) -> int:
        """Snapshot time."""
        return self.tau(i) + 500 * MS

    def sigma(self, i: int) -> int:
        """Submission time."""
        return self.tau(i) + 1500 * MS
