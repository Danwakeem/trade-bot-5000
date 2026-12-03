"""The plan's Appendix A ledger, one test (or group) per example, with its numbers.

Where the plan's numbers cannot be reproduced, a strict xfail states the plan's claim
and says why; the passing test next to it shows what the procedure gives.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest
from sim_helpers import (
    DAY,
    M1,
    M2,
    SESSION,
    answer,
    at,
    case,
    name,
    news_answer,
    one,
    only_copy,
    positions,
    simulator,
    tick,
)

from tradebot.costs import Costs, dec
from tradebot.sessions import SEC
from tradebot.simulator import CANCELLED, CLOSED, CLOSING, OPEN, PENDING, Case, Copy
from tradebot.strategies import (
    Completed,
    ModelStrategy,
    Threshold,
    b2_candidates,
    b2_replicate,
    choose_threshold,
)
from tradebot.support import QuoteBook, Tick, execution_coverage, sample_day

# --- A1 ---------------------------------------------------------------------------------

A1_SCORES = [0.30, 0.35, 0.40, 0.40, 0.45, 0.50, 0.50, 0.50, 0.50, 0.62]


def test_a1_threshold_with_ties():
    threshold = choose_threshold(A1_SCORES, q=0.2)
    assert threshold == Threshold(0.50, strict=True)
    assert not threshold.signals(0.50)
    assert threshold.signals(0.62)


def test_a1_degenerate_scores():
    assert choose_threshold([0.5] * 1000) is None
    assert choose_threshold([0.5] * 1000, q=0.2) == Threshold(0.5, strict=False)
    untested = Copy(M1, M1, (ModelStrategy(M1, False, None),))
    assert positions(simulator(cases=[case()], copies=[untested]).run()) == []


# --- A2 ---------------------------------------------------------------------------------


@pytest.mark.skip(
    reason="A2 is the §2.1-2.2 news features, owned by T-0004 (news.py); not testable here"
)
def test_a2_late_news():
    raise AssertionError


# --- A3, A3', A3'', A4 -------------------------------------------------------------------

A3_Q = tick("10:14:58.200", 49.98, 50.02)
A3_TICKS = [
    A3_Q,
    tick("10:15:01.000", 50.01, 50.04),
    tick("10:15:03.000", 0.00, 50.01),
    tick("10:15:04.000", 50.00, 50.02),
]
A4_TICKS = [tick("10:17:30.000", 50.09, 50.11), tick("10:20:04.000", 49.94, 49.96)]


def a3(ticks=A3_TICKS):
    subject = case(quote=A3_Q, vol=4.0)
    given = answer(subject, 0.55, received=at("10:15:01.100"), sent=at("10:15:00.500"))
    return simulator(ticks, [subject], [given])


def test_a3_entry():
    sim = a3()
    p = one(sim.run(until=at("10:15:01.500")))
    assert (p.state, p.limit, p.shares) == (PENDING, 50.02, 39)
    assert one(sim.run(until=at("10:15:03"))).state == PENDING
    p = one(sim.run(until=at("10:15:04")))
    assert (p.state, p.entry, p.shares, p.f) == (OPEN, 50.02, 39, at("10:15:04"))
    assert (p.stop, p.target) == (49.94, 50.10)
    assert p.f + 300 * SEC == at("10:20:04")


def test_a3_prime_a_stale_sip_quote_does_not_fill():
    stale = tick("10:13:31.500", 49.98, 50.00)
    sim = simulator([stale], [case(quote=A3_Q)])
    assert one(sim.run(until=at("10:15:01.500"))).state == PENDING
    assert one(sim.run(until=at("10:15:59.999999999"))).state == PENDING
    p = one(sim.run(until=at("10:16:00")))
    assert (p.state, p.reason) == (CANCELLED, "unfilled")


@pytest.mark.parametrize("second_bid,state,price", [(49.99, OPEN, None), (49.90, CLOSED, 49.90)])
def test_a3_double_prime_two_updates_at_one_timestamp(second_bid, state, price):
    subject = case(quote=tick("10:14:59", 50.01, 50.05))  # L = 50.05, D = 0.08
    ticks = [tick("10:15:10", 49.98, 50.00), tick("10:15:10", second_bid, 50.20)]
    p = one(simulator(ticks, [subject]).run(until=at("10:15:10")))
    assert (p.entry, p.stop, p.target, p.f) == (50.00, 49.92, 50.08, at("10:15:10"))
    assert (p.state, p.exit_price) == (state, price)
    assert p.fill_quote == ticks[0]


def test_a4_stop_and_time_exit_at_the_same_timestamp():
    result = a3(A3_TICKS + A4_TICKS).run()
    p = one(result)
    assert (p.reason, p.exit_price, p.exit_time) == ("stop", 49.94, at("10:20:04"))
    assert p.duration == 300 * SEC
    account = result.accounts[(M1, name(), DAY)]
    assert account.realized == Decimal("-3.12")
    assert 39 * Decimal("49.94") == Decimal("1947.66")
    sec, taf = Decimal("1947.66") * Decimal("20.6e-6"), 39 * Decimal("0.000195")
    shown = [v.quantize(Decimal("0.00001"), ROUND_HALF_UP) for v in (sec, taf)]
    assert shown == [Decimal("0.04012"), Decimal("0.00761")]
    assert account.fees == sec + taf == Costs(0).sell_fees(DAY, 39, Decimal("1947.66"))
    assert account.net_pnl() == Decimal("-3.17")


# --- A5 ---------------------------------------------------------------------------------


def test_a5_two_signals_for_one_slot():
    held = [f"AAA{n}" for n in range(4)]
    first = [case("11:29:00", symbol=s) for s in held]
    ticks = [tick("11:29:01", 50.00, 50.02, s) for s in held]
    pair = [case("11:30:00", symbol="FAKF"), case("11:30:00", symbol="FAKE")]
    answers = [answer(c) for c in first] + [answer(c, 0.58) for c in pair]
    result = simulator(ticks, first + pair, answers).run(until=at("11:30:01.500"))
    assert [p.symbol for p in positions(result)] == held + ["FAKE"]


# --- A6 ---------------------------------------------------------------------------------


def a6(fill_quote):
    # D = 0.10 (2 x Q_i's 0.05 spread) gives S = 49.90 at an entry of 50.00.
    subject = case("15:47:00", bid=49.95, ask=50.00, vol=1.0)
    ticks = [
        tick("15:47:05", 50.02, 50.04),  # in force at sigma, above the limit
        fill_quote,  # at 15:47:10
        tick("15:50:00", 49.97, 49.99),
        tick("15:52:03", 50.01, 50.03),
        # q_X(16:00): arrives in no update before the close, so nothing exits on it
    ]
    return simulator(ticks, [subject]), ticks


def test_a6_imputed_close_valuation():
    # PLAN APPENDIX ERRATUM (A6): the values here are the §4.1-correct ones.
    # The appendix's fill quote (bid 50.02) cannot have an ask of 50.00; use bid 49.98.
    sim, ticks = a6(tick("15:47:10", 49.98, 50.00))
    p = one(sim.run(until=at("15:52:10")))
    assert (p.entry, p.stop, p.f) == (50.00, 49.90, at("15:47:10"))
    assert (p.state, p.reason, p.g) == (CLOSING, "time", at("15:52:10"))
    p = one(sim.run(until=SESSION.flat))
    assert (p.state, p.reason) == (CLOSING, "time")
    p = one(sim.run())
    assert (p.state, p.imputed, p.reason) == (CLOSED, True, "time")
    assert (p.exit_price, p.exit_time) == (49.97, at("16:00"))
    assert p.duration == 300 * SEC
    assert (p.exit_quote.bid, p.exit_quote.ask) == (49.97, 49.99)  # mid 49.98
    parts = p.cost_parts()
    entry_part = Decimal("50.00") - Decimal("49.99")  # entry less the fill quote's mid
    assert parts["spread"] / p.shares - entry_part == Decimal("0.01")
    assert parts["imputation_gap"] / p.shares == Decimal("50.02") - Decimal("49.98")
    assert not execution_coverage(SESSION, ["FAKE"], QuoteBook(ticks), {"FAKE": True})


@pytest.mark.xfail(
    strict=True,
    reason="plan A6: a fill at 50.00 with a fill-quote bid of 50.02 is a crossed quote, "
    "which §0 makes invalid and step 2a skips, so no fill happens",
)
def test_a6_with_the_appendix_fill_quote_as_stated():
    sim, _ = a6(tick("15:47:10", 50.02, 50.00))
    assert one(sim.run()).entry == 50.00


# --- A7 ---------------------------------------------------------------------------------


class Offers:
    """A stand-in generator that offers the candidates in the appendix's order."""

    def __init__(self, order):
        self.order = order

    def permutation(self, n):
        assert n == len(self.order)
        return self.order


def test_a7_b2_exact_duration():
    book = QuoteBook(
        [
            tick("13:39:54.300", 50.00, 50.02),  # 7.2 s old at 13:40:01.500
            tick("11:03:01", 50.28, 50.30),
            tick("11:07:55", 50.30, 50.32),  # 6.5 s old at 11:08:01.500
            tick("11:08:09.500", 50.40, 50.42),
            tick("10:41:01", 50.08, 50.10),
            tick("10:46:01", 50.06, 50.08),
        ]
    )
    offers = [at("13:40:01.500"), at("11:03:01.500"), at("10:41:01.500")]
    trade = Completed(DAY, "FAKE", at("10:15:04"), 300 * SEC)
    options = b2_candidates(trade, {(DAY, "FAKE"): offers}, {DAY: SESSION.flat}, float("inf"))
    assert options == sorted(offers)
    order = [options.index(s) for s in offers]
    (accepted,) = b2_replicate([trade], [options], book, Offers(order))
    assert (accepted.entry, accepted.exit - accepted.entry) == (at("10:41:01.500"), 300 * SEC)
    assert (accepted.shares, accepted.ask, accepted.bid) == (39, 50.10, 50.06)
    assert accepted.shares * (dec(accepted.bid) - dec(accepted.ask)) == Decimal("-1.56")


# --- A8 ---------------------------------------------------------------------------------


def test_a8_loss_halt_with_a_stale_mark_at_a_boundary():
    held = case("14:00:00", symbol="HELD", bid=48.25, ask=49.00)
    new = case("14:02:00")
    ticks = [
        tick("14:00:01", 48.99, 49.00, "HELD"),
        tick("14:01:54", 48.10, 48.12, "HELD"),  # 6 s old at 14:02:00
        tick("14:02:01", 50.00, 50.02),
    ]
    sim = simulator(ticks, [held, new])
    # The position is 40 shares at 49.00 with S = 47.50; the earlier day is invented.
    sim.run(until=at("14:01:59"))
    account = sim.account(M1, name(), DAY)
    account.realized, account.fees = Decimal("-960"), Decimal("0.40")
    (p,) = account.positions
    assert (p.shares, p.entry, p.stop, p.state) == (40, 49.00, 47.50, OPEN)
    assert sim.day_pnl(account, at("14:02:00")) == Decimal("-1020.40")
    sim.run(until=at("14:02:00"))
    assert account.halted
    assert (p.state, p.reason, p.g) == (CLOSING, "halt", at("14:02:00"))
    sim.run(until=at("14:02:01.500"))
    assert account.positions == [p]  # the new signal is skipped


# --- A9 ---------------------------------------------------------------------------------


def test_a9_freeze_late_and_unsent_calls():
    fake = case("10:02:00")
    fakf = case("10:02:00", symbol="FAKF", news_bar=True, ret_15m_bps=40.0)
    answers = [
        answer(
            fakf, model=M2, variant="news", sent=at("10:02:00.650"), received=at("10:02:00.900")
        ),
        answer(fake, model=M2, received=at("10:02:00.700"), sent=at("10:02:00.500")),
        news_answer("10:01:59.900", "10:02:00.800", model=M2),
        answer(fake, model=M1, sent=at("10:02:00.550"), received=at("10:02:01.550")),
    ]
    copies = [
        only_copy(M2, momentum=Threshold(0.5, True)),
        only_copy(M1, momentum=Threshold(0.5, True)),
    ]
    result = simulator(cases=[fake, fakf], answers=answers, copies=copies).run()
    assert result.freezes == {M2: at("10:02:00.800")}
    assert result.active_at[at("10:02:00.500")] == (M1, M2)
    assert result.decisions == {fake.key: {(M2, "no_news"): 0.55}}  # recorded, kept
    assert (DAY, "FAKF") in result.sigmas  # in support despite the unsent call
    assert positions(result, M2) == []
    assert result.positions(M2, "B3") == []  # no strategy of a model-2 copy submits
    assert [p.symbol for p in result.positions(M1, "B3")] == ["FAKF"]  # others proceed
    assert positions(result, M1) == []  # model 1's answer was late


# --- A10 --------------------------------------------------------------------------------


def a10_in_support():
    """Offline from 10:01 to 13:30: no snapshot record for those snapshots."""
    symbols = [f"S{n}" for n in range(10)]
    cases = []
    for i in SESSION.eligible_bars:
        online = not at("10:01") <= SESSION.kappa(i) <= at("13:30")
        for symbol in symbols:
            quote = Tick(SESSION.tau(i), symbol, 49.98, 50.02)
            cases.append(Case(date(2026, 11, 17), i, symbol, quote, 4.0, recorded=online))
    result = simulator(cases=cases, answers=[]).run()
    return sum(map(len, result.sigmas.values())), len(cases)


def test_a10_excluded_session():
    # PLAN APPENDIX ERRATUM (A10): 1,400 is the §4.1-correct count, not 1,340.
    supported, eligible = a10_in_support()
    assert eligible == 3490
    assert supported == 1400  # kappa 13:30:00.500 is the first after the outage
    assert not sample_day(True, supported, eligible)


@pytest.mark.xfail(
    strict=True,
    reason="plan A10 says 1,340 cases are in support; an outage 10:01-13:30 leaves 1,400 "
    "(1,390 if back by 13:30:00.000), or 800 after the news condition's 60 minutes",
)
def test_a10_count_as_stated():
    assert a10_in_support()[0] == 1340


# --- A11 --------------------------------------------------------------------------------


def test_a11_comparison_arithmetic_only():
    """§7 is a later task: this only checks the appendix's own numbers."""
    delta = [-4.37, 2.10, 6.00]
    t = sum(delta) / 3
    resampled = sum(delta[d - 1] for d in (2, 2, 3)) / 3
    assert round(t, 4) == 1.2433
    assert round(resampled, 2) == 3.40
    assert round(resampled - t, 4) == 2.1567
    assert resampled - t >= t
