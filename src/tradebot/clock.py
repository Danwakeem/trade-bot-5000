"""The injectable clock. All budgets (D-0003) and data ages (D-0006) are measured on it."""

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class SimulatedClock:
    """Replay and test clock: it moves only when told to."""

    def __init__(self, start: datetime = datetime(2000, 1, 1, tzinfo=UTC)):
        self._now = start

    def now(self) -> datetime:
        return self._now

    def set(self, when: datetime) -> None:
        self._now = when

    def advance(self, ms: float) -> None:
        self._now += timedelta(milliseconds=ms)


def ms_between(start: datetime, end: datetime) -> float:
    return (end - start) / timedelta(milliseconds=1)
