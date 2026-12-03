"""Seeded random quote streams through the simulator, plus costs, limits and B2.

Plan §4.1 step 7.4 lets an order fill at once on the quote in force at submission, which
may be stamped before it. That one quote is therefore the only earlier quote allowed.
"""

import random
from datetime import date
from decimal import Decimal

import numpy as np
import pytest
from sim_helpers import (
    ABOVE_HALF,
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
    only_copy,
    positions,
    quote_tick,
    simulator,
    tick,
)

from tradebot import strategies
from tradebot.costs import Costs, ceil_cent
from tradebot.sessions import FRESH, MS, SEC, is_fresh
from tradebot.simulator import CANCELLED, CLOSED, CLOSING, OPEN, Copy
from tradebot.strategies import (
    Completed,
    ModelStrategy,
    Momentum,
    Threshold,
    b2_candidates,
    choose_threshold,
    run_b2,
)
from tradebot.support import QuoteBook, execution_coverage, sample_day

SYMBOLS = [f"S{n}" for n in range(8)]


def random_world(seed):
    rng = random.Random(seed)
    start = at("10:01:00")
    ticks, prices = [], {s: 50.0 for s in SYMBOLS}
    gap = rng.choice([0.7, 3, 20])  # seconds between updates: dense to very sparse
    x = start
    while x < start + 20 * 60 * SEC:
        x += rng.choice([0, 1, int(rng.expovariate(1 / gap) * SEC)])
        symbol = rng.choice(SYMBOLS)
        prices[symbol] = max(
            40.0, round(prices[symbol] + rng.choice([-0.1, -0.02, 0, 0.02, 0.1]), 2)
        )
        bid = round(prices[symbol] - rng.choice([0.01, 0.02]), 2)
        ask = rng.choice([prices[symbol]] * 8 + [round(bid - 0.01, 2), 0.0])  # some are invalid
        ticks.append(quote_tick(x, symbol, bid, ask))
    # Half the seeds stop quoting early, so positions meet the close unquoted.
    if seed % 2:
        ticks = [t for t in ticks if t.t < start + 8 * 60 * SEC]
    book = QuoteBook(ticks)
    cases = []
    for minute in range(1, 18):
        tau = f"10:{minute + 1:02d}:00"
        for symbol in SYMBOLS:
            quote = book.fresh_at(symbol, at(tau))
            if quote is None or quote.ask <= quote.bid or rng.random() < 0.4:
                continue
            cases.append(
                case(
                    tau,
                    symbol=symbol,
                    quote=quote,
                    vol=rng.choice([0.5, 4, 20]),
                    ret_15m_bps=rng.uniform(-100, 100),
                )
            )
    answers = [answer(c, rng.random()) for c in cases]
    return ticks, cases, answers, only_copy(momentum=ABOVE_HALF)


def test_no_fill_or_exit_uses_an_earlier_or_unquoted_price():
    seen = {"immediate": 0, "later": 0, "stop": 0, "target": 0, "time": 0, "imputed": 0}
    for seed in range(60):
        ticks, cases, answers, copy = random_world(seed)
        result = simulator(ticks, cases, answers, [copy]).run()
        book = QuoteBook(ticks)
        quoted = set(map(id, ticks))
        for account in result.accounts.values():
            for p in account.positions:
                if p.state == CANCELLED:
                    assert p.f is None
                    continue
                assert p.state == CLOSED  # nothing outlives the session
                assert p.f >= p.sigma and p.exit_time >= p.f
                assert id(p.fill_quote) in quoted and id(p.exit_quote) in quoted
                assert p.fill_quote.valid and p.exit_quote.valid
                assert p.entry == p.fill_quote.ask <= p.limit
                if p.fill_quote.t < p.sigma:  # only the book in force at submission
                    assert p.f == p.sigma and is_fresh(p.sigma, p.fill_quote.t)
                    assert p.fill_quote == book.at(p.symbol, p.sigma)
                    seen["immediate"] += 1
                else:
                    assert p.fill_quote.t == p.f <= p.window_end
                    seen["later"] += 1
                assert p.exit_quote.t >= p.sigma or p.exit_quote is p.fill_quote
                assert p.exit_quote.t <= p.exit_time
                if p.imputed:
                    later = [
                        q.bid
                        for q in ticks
                        if q.symbol == p.symbol and q.valid and p.f < q.t <= SESSION.close
                    ]
                    assert p.exit_price == min([p.fill_quote.bid, *later]) == p.exit_quote.bid
                    seen["imputed"] += 1
                    continue
                assert p.exit_time - p.exit_quote.t <= FRESH
                if p.reason == "target":
                    assert p.exit_price == p.target <= p.exit_quote.bid
                else:
                    assert p.exit_price == p.exit_quote.bid
                if p.reason in seen:
                    seen[p.reason] += 1
    assert all(seen.values()), seen  # the streams exercised every path


def test_d0006_limits_hold_at_every_event():
    for seed in range(20):
        ticks, cases, answers, copy = random_world(seed)
        sim = simulator(ticks, cases, answers, [copy])
        while sim._queue:
            sim.run(until=sim._queue[0])
            for account in sim.accounts.values():
                live = account.live()
                assert len(live) <= 5
                assert len({p.symbol for p in live}) == len(live)
                assert sum(p.cost_basis for p in live) <= 10_000  # exact: no tolerance
                assert all(p.shares * D(p.limit) <= 2000 for p in live)


def test_nothing_is_open_after_the_flat_time_when_quotes_continue():
    late = case("15:49:00", quote=tick("15:48:58", 49.98, 50.02))
    ticks = [tick(f"15:5{m}:{s:02d}", 50.00, 50.02) for m in range(0, 6) for s in (1, 30)]
    ticks = [tick("15:49:01", 50.00, 50.02), *ticks]
    p = one(simulator(ticks, [late]).run(until=SESSION.flat + 5 * SEC))
    assert p.state == CLOSED and p.exit_time <= SESSION.flat


@pytest.mark.parametrize("loss,halted", [("999.99", False), ("1000.00", True)])
def test_the_daily_loss_halt_boundary_and_reset(loss, halted):
    sim = simulator(cases=[case()])
    account = sim.account(M1, name(), DAY)
    account.realized = -Decimal(loss)
    sim.run()
    assert account.halted is halted
    assert (account.positions == ()) is halted
    assert sim.account(M1, name(), date(2026, 11, 18)).realized == 0  # a fresh account


def test_a_halt_cancels_pending_orders_and_closes_open_positions_at_a_fresh_bid():
    cases = [case("10:15:00", symbol="OPEN"), case("10:15:00", symbol="WAIT")]
    ticks = [
        tick("10:15:01", 50.00, 50.02, "OPEN"),
        tick("10:15:01", 50.10, 50.12, "WAIT"),
        tick("10:15:59", 49.99, 50.01, "OPEN"),
    ]
    sim = simulator(ticks, cases)
    sim.run(until=at("10:15:01.500"))
    sim.account(M1, name(), DAY).realized = Decimal("-1000.0")
    opened, waiting = positions(sim.run(until=at("10:16:00")))
    assert (opened.state, opened.reason, opened.exit_price) == (CLOSED, "halt", D("49.99"))
    assert (waiting.state, waiting.reason) == (CANCELLED, "halt")


def test_an_exit_triggers_the_loss_check_between_decision_times():
    cases = [case(symbol="DOWN"), case(symbol="OTHER")]
    ticks = [
        tick("10:15:01", 50.00, 50.02, "DOWN"),
        tick("10:15:01", 50.00, 50.02, "OTHER"),
        tick("10:15:30", 40.00, 40.02, "DOWN"),  # stopped: 39 x -10.02
    ]
    sim = simulator(ticks, cases)
    sim.run(until=at("10:15:01.500"))
    sim.account(M1, name(), DAY).realized = Decimal("-700.0")
    sim.run(until=at("10:15:30"))
    account = sim.account(M1, name(), DAY)
    assert account.halted
    assert [(p.state, p.reason) for p in account.positions] == [
        (CLOSED, "stop"),
        (CLOSING, "halt"),
    ]


def test_a_freeze_cancels_pending_orders_but_keeps_open_positions_exiting():
    cases = [case(symbol="OPEN"), case(symbol="WAIT")]
    ticks = [tick("10:15:01", 50.00, 50.02, "OPEN"), tick("10:15:30", 49.0, 49.02, "OPEN")]
    answers = [answer(c) for c in cases] + [news_answer("10:15:09.500", "10:15:10")]
    opened, waiting = positions(simulator(ticks, cases, answers).run())
    assert (waiting.state, waiting.reason) == (CANCELLED, "freeze")
    assert (opened.state, opened.reason) == (CLOSED, "stop")


def test_a_position_stays_open_between_stop_and_target():
    p = one(
        simulator([tick("10:15:01", 50.00, 50.02), tick("10:16:30", 50.09, 50.11)], [case()]).run(
            until=at("10:16:30")
        )
    )
    assert p.state == OPEN
    p = one(
        simulator([tick("10:15:01", 50.00, 50.02), tick("10:16:30", 50.12, 50.14)], [case()]).run()
    )
    assert (p.reason, p.exit_price, p.exit_quote.bid) == ("target", D("50.10"), D("50.12"))


def test_decision_ties_go_by_symbol_and_news_variant_uses_the_news_answer_on_news_bars():
    plain, newsy = case(symbol="A"), case(symbol="B", news_bar=True)
    answers = [
        answer(plain, 0.9),
        answer(newsy, 0.1),
        answer(newsy, 0.8, variant="news"),
    ]
    strategy = ModelStrategy(M1, True, ABOVE_HALF)
    result = simulator(
        cases=[plain, newsy], answers=answers, copies=[Copy(M1, M1, (strategy,))]
    ).run()
    assert [p.symbol for p in result.positions(M1, strategy.name)] == ["A", "B"]


def test_momentum_score():
    score = Momentum(None).score(case(vol=4.0, ret_15m_bps=31.0), {})
    assert score == pytest.approx(31.0 / (4.0 * 15**0.5))
    assert Momentum(None).score(case(vol=0.0, ret_15m_bps=31.0), {}) is None


def test_threshold_prefers_strict_on_a_tie_and_falls_back_to_at_least():
    assert choose_threshold([0.1] * 950 + [0.9] * 50) == Threshold(0.9, strict=False)
    tie = [0.1] * 980 + [0.5] * 15 + [0.9] * 5  # share_> = q / 2, share_>= = 2q
    assert choose_threshold(tie) == Threshold(0.5, strict=True)


# --- costs --------------------------------------------------------------------------------


def test_fee_example_and_limits():
    costs = Costs(D(0))
    assert costs.sell_fees(DAY, 40, Decimal(2000)) == Decimal("0.0412") + Decimal("0.0078")
    assert costs.sell_fees(DAY, 1_000_000, Decimal(0)) == Decimal("9.79")
    assert Costs(D("0.001")).sell_fees(DAY, 40, Decimal(2000)) == Decimal("0.089")
    rates = ((date.min, D("20.6e-6")), (date(2027, 1, 1), D("30e-6")))
    changed = Costs(D(0), sec_rates=rates)
    assert changed.sell_fees(date(2026, 12, 31), 0, Decimal(10**6)) == Decimal("20.6")
    assert changed.sell_fees(date(2027, 1, 1), 0, Decimal(10**6)) == Decimal(30)
    for missing in (None, D("nan"), D(-1)):
        with pytest.raises(ValueError):
            Costs(cat_per_share=missing)
    with pytest.raises(TypeError):
        Costs()


def test_cat_is_charged_on_both_sides_and_daily_fees_round_up_once():
    cases = [case(symbol="A"), case(symbol="B")]
    ticks = [tick("10:15:01", 50.00, 50.02, s) for s in "AB"]
    result = simulator(ticks, cases, costs=Costs(cat_per_share=D("0.001"))).run()
    account = result.accounts[(M1, name(), DAY)]
    sell = Costs(D(0)).sell_fees(DAY, 39, 39 * Decimal("50.00"))
    assert account.fees == 2 * (sell + 2 * 39 * Decimal("0.001"))
    assert account.net_pnl() == 2 * 39 * Decimal("-0.02") - ceil_cent(account.fees)


def test_spread_fees_and_gap_add_up_to_the_cost_against_mids():
    p = one(
        simulator(
            [
                tick("10:15:01", 50.00, 50.02),
                tick("10:17:00", 49.97, 49.99),
                tick("10:18:00", 50.01, 50.03),
            ],
            [case()],
        ).run()
    )
    parts = p.cost_parts()
    at_mids = p.shares * (Decimal("50.02") - Decimal("50.01"))  # close mid - fill mid
    gross = p.shares * (D(p.exit_price) - D(p.entry))
    assert gross == at_mids - parts["spread"] - parts["imputation_gap"]


def test_nothing_shown_before_the_run_contains_pnl():
    result = simulator([tick("10:15:01", 50.00, 50.02)], [case()]).run()
    counts = result.counts()[(M1, name())]
    assert counts["closed"] == counts["imputed"] == 1
    assert set(counts) == {"closed", "imputed", "halted_days"}  # no stop or target split
    shown = repr(result) + repr(result.counts()) + repr(list(result.accounts.values())[0].halted)
    for secret in ("realized", "fees", "-0.78", "50.0"):
        assert secret not in shown


# --- coverage -----------------------------------------------------------------------------


def test_execution_coverage_and_sample_day_thresholds():
    taus = [SESSION.tau(i) for i in SESSION.eligible_bars]  # 349: 95% is 332 (331.55)

    def book(fresh):
        ticks = [quote_tick(t - FRESH, "A", 1.0, 1.1) for t in taus[:fresh]]
        return QuoteBook([*ticks, quote_tick(SESSION.flat, "A", 1.0, 1.1)])

    def covered(fresh, ok=True):
        return execution_coverage(SESSION, ["A"], book(fresh), {"A": ok})

    assert covered(332) and not covered(331) and not covered(349, ok=False)
    no_flat = QuoteBook([quote_tick(t, "A", 1.0, 1.1) for t in taus])
    assert not execution_coverage(SESSION, ["A"], no_flat, {"A": True})
    assert sample_day(True, 1745, 3490) and not sample_day(True, 1744, 3490)
    assert not sample_day(False, 3490, 3490)


# --- B2 -----------------------------------------------------------------------------------


def b2_inputs():
    symbols = [f"S{n}" for n in range(7)]
    rng = random.Random(7)
    ticks = [
        quote_tick(
            at("11:00") + n * SEC, s, round(50.0 - rng.random(), 2), round(50.0 + rng.random(), 2)
        )
        for n in range(1800)
        for s in symbols
    ]
    sigmas = {
        (DAY, s): [at("11:00") + n * 60 * SEC + 1500 * MS for n in range(25)] for s in symbols
    }
    trades = [
        Completed(DAY, s, at("11:00") + n * SEC, (30 + 31 * n) * SEC + n)
        for n, s in enumerate(symbols)
    ]
    return trades, sigmas, {DAY: SESSION.flat}, QuoteBook(ticks)


def test_b2_replicates_are_reproducible_and_match_count_and_exact_durations():
    trades, sigmas, flats, book = b2_inputs()
    costs = Costs(D(0))

    def run(**options):
        cutoff = float("inf")
        return run_b2(trades, sigmas, flats, cutoff, book, costs, **options)

    first, again = run(wanted=50), run(wanted=50)
    assert (first.accepted, first.tried, first.daily) == (again.accepted, again.tried, again.daily)
    assert first.accepted == 50 and "daily" not in repr(first)
    candidates = [strategies.b2_candidates(t, sigmas, flats, float("inf")) for t in trades]
    replicate = strategies.b2_replicate(
        trades,
        candidates,
        book,
        np.random.default_rng(20261202 + 1),  # r = 1
    )
    assert [t.exit - t.entry for t in replicate] == [t.h for t in trades]
    assert len(replicate) == len(trades)
    for t in replicate:
        overlapping = [o for o in replicate if o.entry <= t.entry <= o.exit]
        assert len(overlapping) <= 5
    only = run(wanted=1)
    assert only.daily == strategies.daily_pnl(replicate, costs)
    assert (
        run_b2(trades[::-1], sigmas, flats, float("inf"), book, costs, wanted=50).daily
        == first.daily
    )


def test_b2_takes_the_matched_trades_with_their_durations():
    result = simulator([tick("10:15:01", 50.00, 50.02)], [case()]).run()
    (trade,) = result.matched(M1, name())
    assert trade == Completed(DAY, "FAKE", at("10:15:01.500"), 300 * SEC)  # imputed: g - f


def test_b2_discards_a_replicate_with_no_acceptable_candidate():
    trades, sigmas, flats, book = b2_inputs()
    twice = [Completed(DAY, "S0", at("11:00"), 25 * 60 * SEC)] * 2  # cannot both fit
    result = run_b2(
        twice,
        sigmas,
        flats,
        float("inf"),
        book,
        Costs(D(0)),
        wanted=5,
        max_tries=20,
    )
    assert (result.accepted, result.tried, result.computable) == (0, 20, False)


def test_b2_candidates_stop_at_the_cutoff_and_the_flat_time():
    sigmas = {(DAY, "A"): [at("15:50:01.500"), at("15:49:00"), at("12:00")]}
    trade = Completed(DAY, "A", at("11:00"), 360 * SEC)
    flats = {DAY: SESSION.flat}
    assert b2_candidates(trade, sigmas, flats, float("inf")) == [at("12:00"), at("15:49:00")]
    assert b2_candidates(trade, sigmas, flats, at("15:49:00")) == [at("12:00")]
