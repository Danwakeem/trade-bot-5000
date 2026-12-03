"""Generated sweeps at and around every threshold, each against an oracle that does not
share the implementation's arithmetic: stop and target levels, the day's fee rounding,
the 1% loss limit, the threshold tie rule, and the dispatch / receipt / deadline instants.
"""

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext

import pytest
from sim_helpers import (
    DAY,
    M1,
    SESSION,
    D,
    answer,
    at,
    case,
    name,
    news_answer,
    one,
    positions,
    simulator,
    tick,
)

from tradebot.costs import ceil_cent
from tradebot.sessions import MS
from tradebot.simulator import (
    CLOSED,
    MATCH,
    MISMATCH,
    OPEN,
    Answer,
    model_copy,
    replay_copy,
)
from tradebot.strategies import Threshold, choose_threshold, shares_for

ENTRIES = [100, 101, 997, 2000, 4999, 5000, 5002, 12345, 33333, 199999]  # cents
CENT = Decimal("0.01")


def price(cents: int) -> Decimal:
    return Decimal(cents) / 100


def filled(entry: int, spread: int, vol: float):
    """An immediate fill at `entry` cents; returns (simulator, position)."""
    subject = case(bid=price(entry - spread), ask=price(entry), vol=vol)
    quote = tick("10:15:01", price(entry - 1), price(entry))
    sim = simulator([quote], [subject])
    return sim, one(sim.run(until=at("10:15:01.500")))


def expected_bracket(entry: int, spread: int, vol: float) -> tuple[Decimal, Decimal]:
    p = Decimal(entry) / 100
    vt = 1.5 * (math.sqrt(5.0) * vol / 10000.0) * float(p)  # rule C5, as written
    with localcontext() as context:
        context.prec = 60
        d = max(Decimal(repr(vt)), 2 * Decimal(spread) / 100, Decimal("0.02"))
        stop = max(p - d, CENT).quantize(CENT, ROUND_FLOOR)
        return stop, (p + d).quantize(CENT, ROUND_CEILING)


def vol_for(entry: int, distance: float) -> float:
    return distance / (1.5 * 5**0.5 / 1e4 * (entry / 100))


@pytest.mark.parametrize("entry", ENTRIES)
def test_stop_and_target_are_rounded_once_from_exact_values(entry):
    # Spread-driven D (an exact number of cents), then volatility-driven D a hair either
    # side of a cent.
    inputs = [(spread, 0.0) for spread in (1, 2, 3, 4, 7, 50) if spread < entry]
    for cents in (3, 10, 11, 29, 57):
        for nudge in (-1e-7, -1e-9, -1e-11, 1e-11, 1e-9, 1e-7):
            inputs.append((1, vol_for(entry, cents / 100 + nudge)))
    for spread, vol in inputs:
        _, p = filled(entry, spread, vol)
        stop, target = expected_bracket(entry, spread, vol)
        assert (p.stop, p.target) == (stop, target), (spread, vol)


def test_the_reviewers_bracket_just_over_ten_cents():
    _, p = filled(5000, 4, vol_for(5000, 0.100000001))
    assert (p.stop, p.target) == (D("49.89"), D("50.11"))


@pytest.mark.parametrize("entry", ENTRIES[2:])
def test_exits_happen_exactly_at_the_stop_and_target_levels(entry):
    for spread in (1, 2, 5, 13):
        _, probe = filled(entry, spread, 0.0)
        stop, target = round(probe.stop * 100), round(probe.target * 100)
        assert (stop, target) == (entry - 2 * spread, entry + 2 * spread)
        for bid, reason in [
            (stop - 1, "stop"),
            (stop, "stop"),
            (stop + 1, None),
            (target - 1, None),
            (target, "target"),
            (target + 1, "target"),
        ]:
            sim, _ = filled(entry, spread, 0.0)
            sim._ticks[at("10:15:02")] = [tick("10:15:02", price(bid), price(bid + 1))]
            sim._schedule(at("10:15:02"))
            p = one(sim.run(until=at("10:15:02")))
            assert (p.state, p.reason) == ((OPEN, None) if reason is None else (CLOSED, reason))


def test_daily_fees_round_up_once_and_never_down():
    for cents in range(0, 301):
        exact = Decimal(cents) / 100
        assert ceil_cent(exact) == exact
        for tiny in ("1e-18", "5e-11", "0.000000001"):
            assert ceil_cent(exact + Decimal(tiny)) == exact + CENT
            if cents:
                assert ceil_cent(exact - Decimal(tiny)) == exact


def test_shares_are_the_exact_floor():
    for cents in range(1, 30_000):
        assert shares_for(price(cents)) == 200_000 // cents


# --- the 1% daily loss limit -----------------------------------------------------------

OFFSETS = ["-0.01", "-1e-10", "-1e-18", "0", "1e-18", "5e-10", "1e-10", "0.01"]


@pytest.mark.parametrize("entry", ENTRIES[2:7])
@pytest.mark.parametrize("quoted", [True, False], ids=["fresh-mark", "stale-mark"])
def test_the_halt_is_exactly_at_or_below_minus_1000(entry, quoted):
    for spread in (2, 9):
        stop = entry - 2 * spread
        last_bid = entry - spread  # above S: a stale mark uses S, a fresh one the bid
        for offset in OFFSETS:
            subject = case(bid=price(entry - spread), ask=price(entry), vol=0.0)
            ticks = [tick("10:15:01", price(entry - 1), price(entry))]
            mark_time = "10:15:59" if quoted else "10:15:30"
            ticks.append(tick(mark_time, price(last_bid), price(entry + 1)))
            sim = simulator(ticks, [subject])
            position = one(sim.run(until=at("10:15:01.500")))
            account = sim.account(M1, name(), DAY)
            account.fees = Decimal("0.4000001")
            mark = last_bid if quoted else stop
            open_pnl = position.shares * Decimal(mark - entry) / 100
            account.realized = Decimal(-1000) + account.fees - open_pnl + Decimal(offset)
            sim.run(until=at("10:16:00"))
            assert account.halted is (Decimal(offset) <= 0), (spread, offset)


# --- the threshold tie rule ------------------------------------------------------------


def oracle_strict(above: int, at_least: int, n: int, q: str) -> bool:
    with localcontext() as context:
        context.prec = 60
        over = abs((Decimal(above) / n / Decimal(q)).ln())
        under = abs((Decimal(at_least) / n / Decimal(q)).ln())
        return over <= under + Decimal("1e-50")  # equal logs differ only past this


def threshold_for(n: int, above: int, at_least: int, q: float) -> Threshold | None:
    return choose_threshold([0.1] * (n - at_least) + [0.5] * (at_least - above) + [0.9] * above, q)


@pytest.mark.parametrize("q", ["0.005", "0.01", "0.02"])
def test_the_comparator_follows_the_exact_log_distances_at_and_near_ties(q):
    target, checked, ties = Decimal(q), 0, 0
    for n in [*range(1000, 3001, 200), 16249, 20000, 24570]:
        for above in range(1, int(target * n) + 1, max(1, int(target * n) // 12)):
            mirror = int(round((target * n) ** 2 / above))  # at_least that would tie
            for at_least in (mirror - 1, mirror, mirror + 1):
                if not above < at_least <= n:
                    continue
                theta_index = int(
                    ((n - 1) * (1 - target)).to_integral_value(rounding=ROUND_CEILING)
                )
                if not n - at_least <= theta_index < n - above:
                    continue  # then 0.5 is not the quantile
                got = threshold_for(n, above, at_least, float(q))
                assert got == Threshold(0.5, oracle_strict(above, at_least, n, q)), (
                    n,
                    above,
                    at_least,
                )
                checked += 1
                ties += above * at_least == (target * n) ** 2
    assert checked > 50 and ties


def near_ties():
    """at_least * above * 10,000 = n^2 - 1 at q = 0.01: ">=" is closer by under 1e-8."""
    found = []
    for above in (3, 7, 11, 13):
        for n in range(10_000, 100_000):
            at_least, rest = divmod(n * n - 1, 10_000 * above)
            if rest == 0 and above < at_least <= n:
                index = int(((n - 1) * Decimal("0.99")).to_integral_value(ROUND_CEILING))
                if n - at_least <= index < n - above:
                    found.append((n, above, at_least))
    return found


def test_near_ties_closer_than_any_tolerance_take_at_least():
    cases = near_ties()
    assert (16249, 3, 8801) in cases and len(cases) >= 3
    for n, above, at_least in cases:
        over, under = n / (100 * above), 100 * at_least / n
        assert abs(over - under) / over < 1e-8  # a tolerance would call this a tie
        assert threshold_for(n, above, at_least, 0.01) == Threshold(0.5, strict=False)


def test_the_reviewers_near_tie_takes_at_least():
    assert threshold_for(16249, 3, 8801, 0.01) == Threshold(0.5, strict=False)
    with pytest.raises(ValueError):
        choose_threshold([0.1, float("nan")])


# --- dispatch, receipt and deadline instants -------------------------------------------

KAPPA, SIGMA = at("10:15:00.500"), at("10:15:01.500")
NEAR = (-1, 0, 1)
SENDS = sorted({base + d for base in (KAPPA - 200 * MS, KAPPA, KAPPA + 100 * MS) for d in NEAR})


def receipts(sent: int):
    bases = (sent, KAPPA - 100 * MS, KAPPA, SIGMA, sent + 1000 * MS)
    return sorted({b + d for b in bases for d in NEAR if b + d >= sent})


def on_time(sent: int, received: int) -> bool:
    return (
        KAPPA <= sent <= KAPPA + 100 * MS
        and KAPPA < received <= SIGMA
        and received - sent <= 1000 * MS
    )


@pytest.mark.parametrize("sent", SENDS)
def test_only_an_answer_to_a_dispatched_call_in_time_can_trade(sent):
    subject = case()
    for received in receipts(sent):
        given = Answer(received, sent, 0, M1, MATCH, 0.9, subject.key, "no_news")
        result = simulator(cases=[subject], answers=[given]).run()
        expected = on_time(sent, received)
        assert (len(positions(result)) == 1) is expected, (sent - KAPPA, received - KAPPA)
        assert bool(result.decisions) is expected
        assert result.telemetry == [(received, M1, MATCH, expected)]


@pytest.mark.parametrize("sent", SENDS)
def test_a_mismatch_freezes_at_receipt_only_if_eligible(sent):
    first, following = case(), case("10:16:00", symbol="FAKF")
    for received in receipts(sent):
        given = Answer(received, sent, 0, M1, MISMATCH, None, first.key, "no_news")
        result = simulator(cases=[first, following], answers=[given]).run()
        if on_time(sent, received):
            expected = received
        else:  # deferred to the first snapshot time strictly after receipt
            kappas = (SESSION.kappa(i) for i in SESSION.eligible_bars)
            expected = next(k for k in kappas if k > received)
        assert result.freezes == {M1: expected}, (sent - KAPPA, received - KAPPA)


def test_headline_calls_need_only_their_latency():
    for latency, eligible in [(1000 * MS, True), (1000 * MS + 1, False)]:
        sent = at("09:00")
        given = Answer(sent + latency, sent, 0, M1, MISMATCH)
        result = simulator(cases=[case()], answers=[given]).run()
        first_snapshot = SESSION.kappa(30)  # 10:01:00.500
        assert result.freezes[M1] == (sent + latency if eligible else first_snapshot)
    with pytest.raises(ValueError):
        simulator(answers=[news_answer("09:00:01", "09:00:00")])


def test_an_answer_for_a_case_that_was_never_computed_is_never_eligible():
    unrecorded = case(computed=False)
    result = simulator(cases=[unrecorded], answers=[answer(unrecorded)]).run()
    assert result.decisions == {} and result.telemetry[0][3] is False
    result = simulator(cases=[], answers=[answer(case())]).run()
    assert result.decisions == {} and result.telemetry[0][3] is False


# --- replay has no news (§1.5) ---------------------------------------------------------


@pytest.mark.parametrize("threshold", [Threshold(0.5, True), None])
def test_replay_refuses_a_news_strategy_even_without_a_threshold(threshold):
    given = model_copy(M1, Threshold(0.5, True), threshold, None)
    with pytest.raises(ValueError, match="no news strategy"):
        simulator(cases=[case()], copies=[given], replay=True)
    simulator(cases=[case()], copies=[given])  # shadow runs it


def test_a_replay_copy_runs_only_the_strategies_without_news():
    copy = replay_copy(M1, Threshold(0.5, True), Threshold(0.5, True))
    assert [s.name for s in copy.strategies] == [name(), "B3"]
    result = simulator(cases=[case()], copies=[copy], replay=True).run()
    assert len(positions(result)) == 1
