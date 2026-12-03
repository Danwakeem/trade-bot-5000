"""A wall-clock step can neither shrink nor reset elapsed time (D-0003, D-0006).

These drive the real SystemClock from a fake "world" with separate true elapsed time and
wall clock, so jumps and pauses can be injected anywhere.
"""

from datetime import UTC, datetime, timedelta

import pytest
from helpers import FIXTURES, FakeTransport, client, config

from tradebot.broker import FakeBroker
from tradebot.clock import SystemClock
from tradebot.datasource import ReplayDataSource
from tradebot.declog import DecisionLog
from tradebot.engine import Engine

CLOSE = datetime(2026, 11, 17, 14, 50, tzinfo=UTC)
PAUSE = 1.6  # seconds: over the 1,500 ms budget
JUMPS = [-3600, -3, -1, -0.2, 0, 0.2, 3, 3600]  # wall-clock steps in seconds


class World:
    def __init__(self):
        self.elapsed_ns = 0  # true time since 100 ms after the bar closed, plus an offset
        self.step = timedelta()

    def mono(self) -> int:
        return 5_000_000_000 + self.elapsed_ns

    def wall(self) -> datetime:
        return CLOSE + timedelta(microseconds=100_000 + self.elapsed_ns // 1000) + self.step

    def disturb(self, jump: float, pause: float = PAUSE):
        self.step += timedelta(seconds=jump)
        self.elapsed_ns += int(pause * 1e9)

    def ms_since_close(self) -> float:
        return 100 + self.elapsed_ns / 1e6


class Broker(FakeBroker):
    def __init__(self, world, on_is_busy=None):
        super().__init__()
        self.world, self.on_is_busy = world, on_is_busy
        self.submitted_after_ms = []

    def is_busy(self, symbol):
        if self.on_is_busy:
            self.on_is_busy()
            self.on_is_busy = None
        return super().is_busy(symbol)

    def submit(self, order):
        self.submitted_after_ms.append(self.world.ms_since_close())
        super().submit(order)


def decide(tmp_path, world, clock, broker, transport=None, before_entry=None):
    log = DecisionLog(tmp_path / "d.duckdb")
    data = ReplayDataSource.from_directory(FIXTURES / "market")
    subject = client(transport or FakeTransport(), clock)
    engine = Engine(config(use_news=False), clock, data, subject, broker, log, "r")
    if before_entry:
        before_entry()
    row = engine.on_bar_close("SYNA", CLOSE)
    (logged,) = log.rows("SELECT * FROM decisions")
    assert (logged["action"], logged["reason"]) == (row.action, row.reason)
    log.close()
    return row


def test_control_without_disturbance_it_orders(tmp_path):
    world = World()
    broker = Broker(world)
    row = decide(tmp_path, world, SystemClock(world.wall, world.mono), broker)
    assert (row.action, broker.submitted_after_ms) == ("order", [100])


@pytest.mark.parametrize("jump", JUMPS)
@pytest.mark.parametrize("where", ["before_entry", "during_model_call", "before_submit"])
def test_a_pause_over_budget_skips_the_bar_whatever_the_wall_clock_did(tmp_path, jump, where):
    world = World()
    clock = SystemClock(world.wall, world.mono)

    def disturb():
        world.disturb(jump)

    class Slow(FakeTransport):
        def post(self, *args):
            disturb()
            return super().post(*args)

    broker = Broker(world, on_is_busy=disturb if where == "before_submit" else None)
    row = decide(
        tmp_path,
        world,
        clock,
        broker,
        transport=Slow() if where == "during_model_call" else None,
        before_entry=disturb if where == "before_entry" else None,
    )
    assert broker.submitted_after_ms == []
    assert row.action == "skipped"
    assert row.reason.startswith(("budget_exceeded", "clock_drift"))
    assert row.total_ms == pytest.approx(1700)  # the true time, not what the wall claims


@pytest.mark.parametrize("jump", [-3, 0, 3])
@pytest.mark.parametrize("source", ["mono", "wall"])
def test_no_single_clock_read_can_hide_a_pause(tmp_path, jump, source):
    """Disturb the world inside the Nth read, for every N, including the anchor's own."""
    for nth in range(1, 40):
        world = World()
        reads = []

        def reading(name, world=world, reads=reads, nth=nth):
            value = getattr(world, name)
            if name == source:
                reads.append(1)
                if len(reads) == nth:
                    world.disturb(jump)
            return value()

        clock = SystemClock(lambda r=reading: r("wall"), lambda r=reading: r("mono"))
        broker = Broker(world)
        directory = tmp_path / str(nth)
        directory.mkdir()
        decide(directory, world, clock, broker)
        assert all(ms <= 1500 for ms in broker.submitted_after_ms), f"read {nth}"
        if len(reads) < nth:
            return
    pytest.fail("raise the range: not every read was disturbed")


@pytest.mark.parametrize("jump,action", [(-3, "skipped"), (-0.2, "order"), (3, "skipped")])
def test_a_wall_step_without_a_pause_does_not_reset_or_invent_time(tmp_path, jump, action):
    world = World()
    clock = SystemClock(world.wall, world.mono)

    class Stepping(FakeTransport):
        def post(self, *args):
            world.disturb(jump, pause=0.3)
            return super().post(*args)

    broker = Broker(world)
    row = decide(tmp_path, world, clock, broker, transport=Stepping())
    # Elapsed time is the true time...
    assert (row.model_ms, row.total_ms) == (300, 400)
    # ...and, separately, a step beyond the tolerance during the decision stops the order.
    assert row.action == action
    assert broker.submitted_after_ms == ([400] if action == "order" else [])
    if action == "skipped":
        assert row.reason == "clock_drift"


@pytest.mark.parametrize("jump", [-3, -1, 1, 3])
def test_no_trading_while_the_wall_clock_disagrees_with_its_anchor(tmp_path, jump):
    world = World()
    clock = SystemClock(world.wall, world.mono)
    broker = Broker(world)
    row = decide(
        tmp_path, world, clock, broker, before_entry=lambda: world.disturb(jump, pause=0.1)
    )
    assert (row.action, row.reason) == ("skipped", "clock_drift")
    assert broker.submitted_after_ms == []


@pytest.mark.parametrize("jump", [-5, 5])
def test_the_client_timeout_ignores_the_wall_clock(jump):
    world = World()

    class Slow(FakeTransport):
        def post(self, *args):
            world.disturb(jump, pause=1.2)
            return super().post(*args)

    reply = client(Slow(), SystemClock(world.wall, world.mono)).decide({})
    assert (reply.reason, reply.latency_ms) == ("timeout", 1200)


def test_data_that_ages_during_a_decision_is_not_traded_on(tmp_path):
    world = World()
    clock = SystemClock(world.wall, world.mono)
    # 5 s go by just before the submit gate; the wall agrees, so only age can refuse.
    broker = Broker(world, on_is_busy=lambda: world.disturb(0, pause=5))
    row = decide(tmp_path, world, clock, broker)
    assert (row.action, row.reason) == ("skipped", "stale_data")
    assert broker.submitted_after_ms == []


@pytest.mark.parametrize("step", [-0.3, 0.3])
@pytest.mark.parametrize("paused_read", [1, 2, 3])
def test_a_pause_inside_a_sample_cannot_hide_drift(step, paused_read):
    """Found by the generated test: a pause between reads cancelled out a forward step."""
    world = World()
    reads = []

    def read(value):
        reads.append(1)
        if len(reads) == paused_read:
            world.disturb(0, pause=0.1)
        return value()

    clock = SystemClock(world.wall, world.mono)
    clock._wall, clock._monotonic_ns = lambda: read(world.wall), lambda: read(world.mono)
    world.disturb(step, pause=0)
    sample = clock.sample()
    assert abs(sample.drift) >= timedelta(milliseconds=300)
    assert sample.monotonic_ns == world.mono()  # the pause counted as elapsed


def test_the_default_system_clock_runs():
    clock = SystemClock()
    started = clock.monotonic_ns()
    assert clock.monotonic_ns() >= started
    assert abs(clock.sample().drift) < timedelta(milliseconds=250)
