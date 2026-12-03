"""The injectable clock. All budgets (D-0003) and data ages (D-0006) are measured on it."""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """Wall time that never falls behind the monotonic clock.

    A wall clock stepped backwards cannot stretch a budget or make old data look fresh;
    a wall clock that ran on while the machine slept still counts.
    """

    def __init__(
        self,
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self._wall, self._monotonic = wall, monotonic
        self._anchor = (wall(), monotonic())

    def now(self) -> datetime:
        wall, mono = self._anchor
        now = max(self._wall(), wall + timedelta(seconds=self._monotonic() - mono))
        self._anchor = (now, self._monotonic())
        return now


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
