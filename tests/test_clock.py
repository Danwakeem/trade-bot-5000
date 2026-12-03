"""The system clock cannot be used to stretch a budget."""

from datetime import timedelta

from helpers import OPEN

from tradebot.clock import SystemClock, ms_between


def test_a_wall_clock_stepped_back_does_not_hide_elapsed_time():
    wall, mono = [OPEN], [100.0]
    clock = SystemClock(wall=lambda: wall[0], monotonic=lambda: mono[0])
    started = clock.now()
    wall[0] -= timedelta(hours=1)
    mono[0] += 2.0
    assert ms_between(started, clock.now()) == 2000


def test_wall_time_that_passed_during_sleep_still_counts():
    wall, mono = [OPEN], [100.0]
    clock = SystemClock(wall=lambda: wall[0], monotonic=lambda: mono[0])
    wall[0] += timedelta(seconds=30)  # the monotonic clock did not advance
    assert clock.now() == OPEN + timedelta(seconds=30)
