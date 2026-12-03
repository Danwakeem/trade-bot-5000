"""The injectable clock.

Elapsed time (budgets, timeouts, data ages, latencies) comes ONLY from `monotonic_ns`.
Exchange events are wall-clock instants, so `monotonic_ns_at` places one on the monotonic
scale through a single anchor taken when the clock is made: a later wall-clock step, in
either direction, cannot shrink or reset an age. `sample` also reports such a step (the
drift) so that the caller can refuse to act; drift is never used to measure anything.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Must keep counting while the machine sleeps: that is CLOCK_BOOTTIME on Linux and
# CLOCK_MONOTONIC on macOS (where time.monotonic_ns stops during sleep).
_ELAPSED_CLOCK = getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)


@dataclass(frozen=True)
class Reading:
    """One look at the clock, so that checks which belong together share it."""

    monotonic_ns: int
    drift: timedelta  # how far the wall clock is from where the anchor says it should be


class Clock(Protocol):
    def now(self) -> datetime:
        """Wall-clock time, for timestamps only."""

    def monotonic_ns(self) -> int: ...

    def monotonic_ns_at(self, instant: datetime) -> int:
        """The `monotonic_ns` reading that corresponds to a wall-clock instant."""

    def sample(self) -> Reading: ...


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

    def sample(self) -> Reading:
        anchor_wall, anchor_mono = self._anchor
        # The wall read is bracketed by two monotonic reads, and the worse of the two
        # drifts is kept: a pause between reads can then never hide a wall-clock step.
        # The later reading is returned, so such a pause also counts as elapsed time.
        before = self._monotonic_ns()
        wall = self._wall()
        after = self._monotonic_ns()
        drifts = (
            wall - anchor_wall - timedelta(microseconds=(mono - anchor_mono) // 1000)
            for mono in (before, after)
        )
        return Reading(after, max(drifts, key=abs))


class SteadyClock(SystemClock):
    """The recorder's bot clock. `now()` is the wall time at the last anchor plus monotonic
    time since, so a wall-clock step cannot move receipts across a cutoff, and it never
    goes backwards. `resync` takes in a wall correction, and is called only between
    snapshots, when no deadline is pending."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._lock = threading.Lock()
        self._last = self._anchor[0]

    def now(self) -> datetime:
        with self._lock:
            wall, mono = self._anchor
            steady = wall + timedelta(microseconds=(self._monotonic_ns() - mono) // 1000)
            self._last = max(self._last, steady)
            return self._last

    def resync(self) -> timedelta:
        """Re-anchor to the wall clock; returns how far the wall clock had moved."""
        with self._lock:
            before = self._monotonic_ns()
            wall = self._wall()
            anchor_wall, anchor_mono = self._anchor
            moved = wall - anchor_wall - timedelta(microseconds=(before - anchor_mono) // 1000)
            self._anchor = (wall, before)
            return moved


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

    def sample(self) -> Reading:
        return Reading(self.monotonic_ns(), self._step)

    def set(self, when: datetime) -> None:
        self._time = when

    def advance(self, ms: float) -> None:
        self._time += timedelta(milliseconds=ms)

    def step_wall(self, delta: timedelta) -> None:
        self._step += delta
