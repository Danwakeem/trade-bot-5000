"""The injectable clock.

Elapsed time (budgets, timeouts, data ages, latencies) comes ONLY from `monotonic_ns`.
Exchange events are wall-clock instants, so `monotonic_ns_at` places one on the monotonic
scale through a single anchor taken when the clock is made: a later wall-clock step, in
either direction, cannot shrink or reset an age. `wall_drift` reports such a step so that
the caller can refuse to trade; it is never used to measure anything.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Must keep counting while the machine sleeps: that is CLOCK_BOOTTIME on Linux and
# CLOCK_MONOTONIC on macOS (where time.monotonic_ns stops during sleep).
_ELAPSED_CLOCK = getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)


class Clock(Protocol):
    def now(self) -> datetime:
        """Wall-clock time, for timestamps only."""

    def monotonic_ns(self) -> int: ...

    def monotonic_ns_at(self, instant: datetime) -> int:
        """The `monotonic_ns` reading that corresponds to a wall-clock instant."""

    def wall_drift(self) -> timedelta:
        """How far the wall clock now is from where the anchor says it should be."""


def _ns(delta: timedelta) -> int:
    return delta // timedelta(microseconds=1) * 1000


def elapsed_ms(start_ns: int, end_ns: int) -> float:
    return (end_ns - start_ns) / 1_000_000


class SystemClock:
    def __init__(
        self,
        wall: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic_ns: Callable[[], int] = lambda: time.clock_gettime_ns(_ELAPSED_CLOCK),
    ):
        self._wall, self._monotonic_ns = wall, monotonic_ns
        # Monotonic first: a pause between the two reads can only make events look older.
        before = monotonic_ns()
        self._anchor = (wall(), before)

    def now(self) -> datetime:
        return self._wall()

    def monotonic_ns(self) -> int:
        return self._monotonic_ns()

    def monotonic_ns_at(self, instant: datetime) -> int:
        wall, mono = self._anchor
        return mono + _ns(instant - wall)

    def wall_drift(self) -> timedelta:
        wall, mono = self._anchor
        expected = wall + timedelta(microseconds=(self._monotonic_ns() - mono) // 1000)
        return self._wall() - expected


class SimulatedClock:
    """Replay and test clock: it moves only when told to.

    `advance` is time passing. `set` moves to another point of the simulated timeline
    (replay does this for each bar and symbol). `step_wall` changes only what the wall
    clock says, as an NTP correction or a manual change would.
    """

    def __init__(self, start: datetime = datetime(2000, 1, 1, tzinfo=UTC)):
        self._time = start
        self._step = timedelta()

    def now(self) -> datetime:
        return self._time + self._step

    def monotonic_ns(self) -> int:
        return _ns(self._time - _EPOCH)

    def monotonic_ns_at(self, instant: datetime) -> int:
        return _ns(instant - _EPOCH)

    def wall_drift(self) -> timedelta:
        return self._step

    def set(self, when: datetime) -> None:
        self._time = when

    def advance(self, ms: float) -> None:
        self._time += timedelta(milliseconds=ms)

    def step_wall(self, delta: timedelta) -> None:
        self._step += delta
