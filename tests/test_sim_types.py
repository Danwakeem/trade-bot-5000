"""The type boundary (rule C5): prices, sizes and money are Decimal from the moment they
enter, floats are refused, and values that differ only beyond float precision stay apart.
Also the hard caps of rule C1.
"""

from dataclasses import replace
from decimal import Decimal

import pytest
from sim_helpers import DAY, M1, D, at, case, name, one, simulator

from tradebot.costs import Costs, ceil_cent, floor_cent
from tradebot.simulator import CLOSED, OPEN, PENDING, Account, Position
from tradebot.strategies import RandomTrade, run_b2, shares_for
from tradebot.support import QuoteBook, Tick

EPS = Decimal("1e-20")  # far below float64 spacing at these prices
OK = Decimal("50.00")


def position(**changes):
    return replace(Position("FAKE", (DAY, 44, "FAKE"), 0, OK, 39, 0, 4.0, D("0.04")), **changes)


ENTRY_POINTS = {
    "quote bid": lambda v: Tick(0, "FAKE", v, OK),
    "quote ask": lambda v: Tick(0, "FAKE", OK, v),
    "snapshot quote": lambda v: case(quote=Tick(at("10:14:59"), "FAKE", v, v)),
    "limit": lambda v: position(limit=v),
    "quote spread": lambda v: position(quote_spread=v),
    "fill price": lambda v: position(entry=v),
    "stop": lambda v: position(stop=v),
    "target": lambda v: position(target=v),
    "exit price": lambda v: position(exit_price=v),
    "size": shares_for,
    "floor_cent": floor_cent,
    "ceil_cent": ceil_cent,
    "position fees": lambda v: position(fees=v),
    "account P&L": lambda v: Account(realized=v),
    "account fees": lambda v: Account(fees=v),
    "CAT rate": lambda v: Costs(cat_per_share=v),
    "SEC rate": lambda v: Costs(D(0), sec_rates=((DAY, v),)),
    "sale proceeds": lambda v: Costs(D(0)).sell_fees(DAY, 39, v),
    "B2 ask": lambda v: RandomTrade(DAY, "FAKE", 0, 1, 39, v, OK),
    "B2 bid": lambda v: RandomTrade(DAY, "FAKE", 0, 1, 39, OK, v),
}


@pytest.mark.parametrize("enter", ENTRY_POINTS.values(), ids=ENTRY_POINTS.keys())
def test_a_float_is_refused_not_converted(enter):
    for value in (50.0, float("nan")):
        with pytest.raises(TypeError, match="must be a Decimal"):
            enter(value)


def test_no_price_in_a_finished_position_is_a_float():
    subject = case()
    ticks = [Tick(at("10:15:01"), "FAKE", D("50.00"), D("50.02"))]
    p = one(simulator(ticks, [subject]).run())
    values = [p.limit, p.entry, p.stop, p.target, p.exit_price, p.fees, *p.cost_parts().values()]
    assert {type(v) for v in values} == {Decimal}


# --- values that differ only beyond float precision -------------------------------------

LIMITS = ["12.34", "41.64", "50.02", "199.99", "1999.99"]


def run_ticks(subject, quotes, until=None):
    """`quotes` are (clock, bid, ask) with Decimal prices."""
    ticks = [Tick(at(clock), "FAKE", bid, ask) for clock, bid, ask in quotes]
    sim = simulator(ticks, [subject])
    return one(sim.run(until=at(until) if until else None)), ticks


@pytest.mark.parametrize("limit", LIMITS)
def test_the_limit_is_exact(limit):
    limit = D(limit)
    assert float(limit + EPS) == float(limit)  # a float would not tell these apart
    subject = case(bid=limit - D("0.04"), ask=limit)
    for ask, state in [(limit - EPS, OPEN), (limit, OPEN), (limit + EPS, PENDING)]:
        p, _ = run_ticks(subject, [("10:15:02", ask - D("0.01"), ask)], "10:15:02")
        assert p.state == state


@pytest.mark.parametrize("price", LIMITS)
def test_stop_and_target_are_exact(price):
    price = D(price)
    # vol 0 and a 0.04 snapshot spread: D = 0.08.
    subject = case(bid=price - D("0.04"), ask=price, vol=0.0)
    stop, target = price - D("0.08"), price + D("0.08")
    for bid, reason in [
        (stop - EPS, "stop"),
        (stop, "stop"),
        (stop + EPS, None),
        (target - EPS, None),
        (target, "target"),
        (target + EPS, "target"),
    ]:
        quotes = [("10:15:01", price - D("0.01"), price), ("10:16:00", bid, bid + D("0.02"))]
        p, _ = run_ticks(subject, quotes, "10:16:00")
        assert (p.stop, p.target, p.reason) == (stop, target, reason)


@pytest.mark.parametrize("price", LIMITS)
def test_the_bracket_rounds_from_the_exact_entry(price):
    price = D(price)
    subject = case(bid=price - D("0.04"), ask=price + D("0.01"), vol=0.0)  # D = 0.10
    for entry, stop, target in [
        (price - EPS, price - D("0.11"), price + D("0.10")),
        (price, price - D("0.10"), price + D("0.10")),
        (price + EPS, price - D("0.10"), price + D("0.11")),
    ]:
        p, _ = run_ticks(subject, [("10:15:01", entry - D("0.01"), entry)], "10:15:01.500")
        assert (p.entry, p.stop, p.target) == (entry, stop, target)


@pytest.mark.parametrize("bid", LIMITS)
def test_the_imputed_close_takes_the_lowest_bid_and_the_earliest_of_equals(bid):
    bid = D(bid)
    ask = bid + D("0.01")
    subject = case(bid=bid - D("0.01"), ask=ask)
    for later_bid, chosen in [(bid - EPS, 1), (bid, 0), (D(str(bid)), 0), (bid + EPS, 0)]:
        quotes = [("10:15:01", bid, ask), ("10:18:01", later_bid, ask + D("0.04"))]
        p, ticks = run_ticks(subject, quotes)
        assert p.imputed and p.exit_quote is ticks[chosen]
        assert p.exit_price == ticks[chosen].bid
        parts = p.cost_parts()
        mid = (ticks[chosen].bid + ticks[chosen].ask) / 2
        assert parts["imputation_gap"] == p.shares * ((later_bid + ask + D("0.04")) / 2 - mid)


def test_a_locked_quote_is_valid_and_a_barely_crossed_one_is_not():
    assert Tick(0, "FAKE", D("49.97"), D("49.97")).valid
    assert not Tick(0, "FAKE", D("49.97") + EPS, D("49.97")).valid
    assert not Tick(0, "FAKE", D("NaN"), D("49.97")).valid


@pytest.mark.parametrize("shares", [1, 3, 39, 40, 64, 1600])
def test_the_size_floor_is_exact(shares):
    price = D(2000) / shares
    if 2000 % shares:  # not exact: the largest 12-decimal price that still buys `shares`
        price = price.quantize(D("1e-12"), rounding="ROUND_FLOOR")
        assert shares_for(price) == shares
    else:
        assert (shares_for(price - EPS), shares_for(price), shares_for(price + EPS)) == (
            shares,
            shares,
            shares - 1,
        )


def test_the_daily_loss_mark_is_exact():
    for extra, halted in [(-EPS, True), (D(0), True), (EPS, False)]:
        subject = case()
        quotes = [Tick(at("10:15:01"), "FAKE", D("50.00"), D("50.02"))]
        quotes.append(Tick(at("10:15:59"), "FAKE", D("49.99") + extra, D("50.03")))
        sim = simulator(quotes, [subject])
        sim.run(until=at("10:15:01.500"))
        account = sim.account(M1, name(), DAY)
        account.realized = D(-1000) + 39 * D("0.03")
        sim.run(until=at("10:16:00"))
        assert account.halted is halted


def test_a_very_large_target_keeps_every_digit():
    subject = case(vol=1e19)
    p, _ = run_ticks(subject, [("10:15:01", D("50.00"), D("50.02"))], "10:15:01.500")
    assert p.target == p.target.quantize(D("0.01")) and p.target > D("1e17")
    below = p.target - D("0.01")
    quotes = [("10:15:01", D("50.00"), D("50.02")), ("10:16:00", below, below + 1)]
    p, _ = run_ticks(subject, quotes, "10:16:00")
    assert p.state != CLOSED


# --- rule C1: 1,000 and 10,000 are maximums ---------------------------------------------


def b2(**options):
    return run_b2([], {}, {}, float("inf"), QuoteBook([]), Costs(D(0)), **options)


@pytest.mark.parametrize(
    "options",
    [{"wanted": 1001}, {"max_tries": 10_001}, {"wanted": 0}, {"max_tries": 0}, {"wanted": 10**9}],
)
def test_b2_refuses_more_than_the_plan_allows(options):
    with pytest.raises(ValueError, match="rule C1"):
        b2(**options)


def test_b2_accepts_the_maximums_and_anything_lower():
    assert b2().accepted == b2(wanted=1000, max_tries=10_000).accepted == 1000
    assert b2(wanted=3).tried == 3
