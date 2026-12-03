"""Generated disturbances against the timing invariants (D-0003, D-0006).

Each seeded scenario runs consecutive bars through one engine and broker on the real
SystemClock. Wall-clock steps and pauses are injected at every clock read and conversion
and at every call the engine makes; bars arrive early (future), late (stale) or are
swapped for another minute's bar. Reproduce a failure with its seed.
"""

import json
import random
from collections import Counter
from datetime import UTC, datetime, timedelta

from helpers import FIXTURES, FakeTransport, client, config, response

from tradebot.broker import FakeBroker
from tradebot.clock import SystemClock
from tradebot.datasource import ReplayDataSource
from tradebot.declog import DecisionLog
from tradebot.engine import Engine
from tradebot.market import read_parquet

SCENARIOS = 300
BARS_PER_SCENARIO = 8
FIRST_CLOSE = datetime(2026, 11, 17, 14, 47, tzinfo=UTC)  # features are complete from here
TABLES = [read_parquet(FIXTURES / "market", n) for n in ("bars", "quotes", "news")]
MS = timedelta(milliseconds=1)
VALIDATION = {"clock_drift", "clock_behind_data", "stale_data", "mismatched_bar"}


class World:
    """True elapsed time, and a wall clock that may have been stepped away from it."""

    def __init__(self, seed: int):
        self.random = random.Random(seed)
        # Some scenarios are calm so that orders and fills happen; others are hostile.
        self.chance = self.random.choice([0.002, 0.01, 0.03, 0.1])
        self.start = FIRST_CLOSE - timedelta(seconds=1)
        self.elapsed = timedelta()
        self.step = timedelta()
        self.step_seen_by_last_wall_read = timedelta()
        self.quiet = False

    def now(self) -> datetime:  # true time
        return self.start + self.elapsed

    def wall(self) -> datetime:
        self.disturb()
        self.step_seen_by_last_wall_read = self.step
        return self.now() + self.step

    def mono(self) -> int:
        self.disturb()
        return 5_000_000_000 + self.elapsed // timedelta(microseconds=1) * 1000

    def amount(self) -> timedelta:
        r = self.random
        edge = r.choice([1, 249, 250, 251, 1399, 1400, 1401, 1500, 1501, 4999, 5001])
        return MS * r.choice([edge, r.uniform(0, 300), 10 ** r.uniform(0, 7)])

    def disturb(self) -> None:
        r = self.random
        if self.quiet or r.random() >= self.chance:
            return
        kind = r.choice(["pause", "step", "both"])
        if kind != "step":
            self.elapsed += self.amount()
        if kind != "pause":
            # Any size, either direction; sometimes the clock is simply put right.
            self.step = r.choice([timedelta(), self.step + r.choice([-1, 1]) * self.amount()])


class Clock(SystemClock):
    def __init__(self, world: World):
        self.world = world
        super().__init__(world.wall, world.mono)

    def monotonic_ns_at(self, instant):
        self.world.disturb()
        return super().monotonic_ns_at(instant)


class Data(ReplayDataSource):
    def __init__(self, world: World, seen: Counter):
        super().__init__(*TABLES)
        self.world, self.seen = world, seen

    def bar(self, symbol, closes_at):
        self.world.disturb()
        if self.world.random.random() < 0.04:  # a bar from the future or the past
            self.seen["wrong_bar"] += 1
            offset = timedelta(minutes=self.world.random.choice([-5, -1, 1, 3]))
            return super().bar(symbol, closes_at + offset)
        return super().bar(symbol, closes_at)

    def history(self, symbol, asof):
        self.world.disturb()
        return super().history(symbol, asof)

    def quote(self, symbol, asof):
        self.world.disturb()
        return super().quote(symbol, asof)

    def news(self, symbol, asof):
        self.world.disturb()
        return super().news(symbol, asof)


class Model(FakeTransport):
    """Always bullish; news is always fine."""

    def __init__(self, world: World):
        super().__init__()
        self.world = world

    def post(self, headers, body, timeout_s):
        self.world.disturb()
        if "material" in json.loads(body)["questions"]:
            tone = {"positive": 1, "negative": 0, "neutral": 0}
            answers = {
                "material": {"type": "noul", "noul": 0.9},
                "tone": {"type": "choice", "choice": "positive", "probabilities": tone},
            }
            return 200, response(answers=answers)
        return 200, response()


class Broker(FakeBroker):
    """Checks the invariants at the moment of each call, against the truth in `world`.

    Violations are collected, not raised: the engine's fail-closed handler would swallow
    an AssertionError and turn it into a skipped bar.
    """

    def __init__(self, world: World, seen: Counter):
        super().__init__()
        self.world, self.seen = world, seen
        self.symbol = self.closes_at = None
        self.accepted: set[datetime] = set()
        self.violations: list[str] = []

    def check(self, holds: bool, what: str) -> None:
        if not holds:
            self.violations.append(f"{what} (bar closing {self.closes_at:%H:%M})")

    def is_busy(self, symbol):
        self.world.disturb()
        return super().is_busy(symbol)

    def on_bar(self, bar):
        # No disturbance can fall between the validating sample and this call.
        age = self.world.now() - self.closes_at
        drift = abs(self.world.step_seen_by_last_wall_read)
        self.check((bar.symbol, bar.closes_at) == (self.symbol, self.closes_at), "wrong bar used")
        self.check(age >= timedelta(), "a future bar reached the broker")
        self.check(age <= timedelta(seconds=5), f"a bar {age} old reached the broker")
        self.check(drift <= 250 * MS, f"bar used with drift {drift}")
        self.accepted.add(bar.closes_at)
        self.seen["on_bar"] += 1
        trades = super().on_bar(bar)
        self.world.disturb()
        return trades

    def submit(self, order):
        elapsed = self.world.now() - self.closes_at
        # Drift as of the gate's wall read; nothing but a monotonic read follows it.
        drift = abs(self.world.step_seen_by_last_wall_read)
        self.check(timedelta() <= elapsed <= 1500 * MS, f"submit {elapsed} after the close")
        self.check(drift <= 250 * MS, f"submit with drift {drift}")
        self.check(order.decided_at == self.closes_at, "order for another bar")
        stamp_error = abs(order.submitted_at - self.closes_at - elapsed)
        self.check(stamp_error < MS, f"order stamp off by {stamp_error}")
        self.check(self.closes_at in self.accepted, "order on a bar that was never validated")
        self.seen["submit"] += 1
        super().submit(order)
        self.world.disturb()


def scenario(seed: int, seen: Counter) -> None:
    world = World(seed)
    world.quiet = True  # build in peace; the anchor itself is covered in test_clock.py
    clock = Clock(world)
    broker = Broker(world, seen)
    log = DecisionLog(":memory:")
    settings = config(use_news=world.random.random() < 0.3)
    subject = client(Model(world), clock)
    engine = Engine(settings, clock, Data(world, seen), subject, broker, log, "r")
    symbol = "SYNA"
    rows = []
    for number in range(BARS_PER_SCENARIO):
        closes_at = FIRST_CLOSE + timedelta(minutes=number)
        arrival = MS * world.random.choice([100] * 12 + [1450, 1600, 6000, -30_000, -1])
        # True time never goes backwards, whatever the last bar did.
        world.elapsed = max(world.elapsed, closes_at + arrival - world.start)
        broker.symbol, broker.closes_at = symbol, closes_at
        world.quiet = False
        row = engine.on_bar_close(symbol, closes_at)
        world.quiet = True
        rows.append(row)
        assert not broker.violations, broker.violations
        assert not row.reason.startswith("error:"), row.reason
        assert row.action in {"order", "no_trade", "no_decision", "skipped"}, row
        assert row.reason, "a bar was skipped without a reason"
        # A bar refused at validation never reaches the broker. (After validation, the same
        # reasons can come from the quote check or the submit gate; features are then set.)
        if row.reason in {"clock_behind_data", "mismatched_bar"}:
            assert closes_at not in broker.accepted, row.reason
        seen[row.reason.split(":")[0]] += 1
    logged = log.rows("SELECT ts, action, reason FROM decisions ORDER BY ts")
    assert [(r["action"], r["reason"]) for r in logged] == [(r.action, r.reason) for r in rows]
    for trade in log.rows("SELECT * FROM trades"):
        seen["trade"] += 1
        for moment in (trade["entry_ts"] + timedelta(minutes=1), trade["exit_ts"]):
            moment = moment.replace(tzinfo=UTC)
            # A missing-deadline exit is stamped with that bar's start, not its close.
            assert {moment, moment + timedelta(minutes=1)} & broker.accepted, trade
    log.close()


def test_generated_disturbances_never_break_the_timing_invariants():
    seen: Counter = Counter()
    for seed in range(SCENARIOS):
        try:
            scenario(seed, seen)
        except AssertionError as error:
            raise AssertionError(f"seed {seed}: {error}") from error
    # Not vacuous: the generator reached both the actions and every kind of refusal.
    for outcome in (
        "submit",
        "on_bar",
        "trade",
        "up_above_threshold",
        "wrong_bar",
        "budget_exceeded",
    ):
        assert seen[outcome] >= 20, (outcome, seen)
    for refusal in sorted(VALIDATION):
        assert seen[refusal] >= 20, (refusal, seen)
