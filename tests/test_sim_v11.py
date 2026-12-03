"""Fixtures 25-31 of plan version 1.1 (§4.1 rules C1-C7), one test or group per number."""

from datetime import date
from decimal import Decimal, localcontext

import numpy as np
import pytest
from sim_helpers import (
    ABOVE_HALF,
    DAY,
    M1,
    M2,
    SESSION,
    D,
    answer,
    at,
    case,
    name,
    one,
    positions,
    quote_tick,
    simulator,
    tick,
)

from tradebot import strategies
from tradebot.costs import Costs, ceil_cent
from tradebot.sessions import SEC, Session, et_ns
from tradebot.simulator import (
    CLOSED,
    MISMATCH,
    OPEN,
    Answer,
    Copy,
    model_copy,
    replay_copy,
)
from tradebot.strategies import (
    Completed,
    ModelStrategy,
    Threshold,
    b2_candidates,
    choose_threshold,
    run_b2,
)
from tradebot.support import QuoteBook

# --- 25: halt scope and boundary --------------------------------------------------------


def test_fixture_25_halt_scope_and_boundary():
    a_symbols = [f"A{n}" for n in range(5)]
    b_symbols = [f"B{n}" for n in range(5)]
    early = case("10:15:00", symbol="EARLY", bid=44.41, ask=44.43, vol=0.0)
    # Q_i's 3.00 spread gives the extreme D = 6.00, so S = 44.00 at 50.00.
    held = [
        case("15:46:00", symbol=s, quote=tick("15:45:59", 47.0, 50.0, s), vol=0.0)
        for s in a_symbols + b_symbols
    ]
    ticks = [
        tick("10:15:01", 44.42, 44.43, "EARLY"),
        tick("10:20:00", 44.44, 44.46, "EARLY"),
    ]
    for symbol in a_symbols + b_symbols:
        ticks.append(tick("15:46:01", 49.99, 50.00, symbol))
        # Fresh, harmless marks at each earlier tau.
        ticks += [tick(f"15:{m}:59", 49.99, 50.01, symbol) for m in (46, 47, 48, 49)]
        bid = 44.99 if symbol == "B4" else 45.00
        ticks.append(tick("15:50:58", bid, 50.01, symbol))
    answers = [answer(c, model=M1) for c in held if c.symbol in a_symbols]
    answers += [answer(c, model=M2) for c in [early, *held] if c.symbol not in a_symbols]
    a, b = ModelStrategy(M1, False, ABOVE_HALF), ModelStrategy(M2, False, ABOVE_HALF)
    copies = [Copy("one", None, (a, b)), Copy("other", None, (b,))]
    sim = simulator(ticks, [early, *held], answers, copies)
    result = sim.run(until=at("15:50:59"))
    accounts = {k[:2]: v for k, v in result.accounts.items()}
    assert not any(v.halted for v in accounts.values())
    first = accounts[("one", b.name)].positions[0]
    assert (first.shares, first.entry, first.exit_price, first.reason) == (
        45,
        D("44.43"),
        D("44.44"),
        "time",
    )
    assert accounts[("one", b.name)].fees == Decimal("0.04119588") + Decimal("0.008775")
    at_risk = accounts[("one", a.name)].positions
    assert {(p.shares, p.entry, p.stop, p.state) for p in at_risk} == {(40, 50.0, 44.0, OPEN)}

    assert sim.day_pnl(accounts[("one", a.name)], at("15:51:00")) == Decimal("-1000.00")
    assert sim.day_pnl(accounts[("one", b.name)], at("15:51:00")) == Decimal("-999.99997088")
    sim.run(until=at("15:51:00"))
    assert accounts[("one", a.name)].halted
    assert {(p.state, p.reason, p.exit_price, p.exit_time) for p in at_risk} == {
        (CLOSED, "halt", 45.0, at("15:51:00"))
    }
    for key in [("one", b.name), ("other", b.name)]:
        assert not accounts[key].halted
        assert [p.state for p in accounts[key].live()] == [OPEN] * 5


# --- 26: deferred freeze at a scheduled snapshot ----------------------------------------


def late_mismatch(subject, received: str) -> Answer:
    kappa = SESSION.kappa(subject.i)
    return Answer(at(received), kappa + 100_000_000, 0, M2, MISMATCH, None, subject.key, "no_news")


def test_fixture_26_a_deferred_freeze_ignores_bot_uptime():
    subject = case("10:15:00")
    offline = [case(f"10:{m}:00", symbol="FAKF", recorded=False) for m in range(16, 20)]
    back = case("10:20:00", symbol="FAKF")
    result = simulator(
        cases=[subject, *offline, back],
        answers=[late_mismatch(subject, "10:15:01.550")],
        copies=[Copy(M2, M2, ())],
    ).run()
    cutoff = at("10:16:00.500")
    assert result.freezes == {M2: cutoff} and result.cutoff(M2) == cutoff
    sigmas = {(DAY, "X"): [at("10:15:01.500"), at("10:16:01.500")]}
    trade = Completed(DAY, "X", at("10:00"), 60 * SEC)
    assert b2_candidates(trade, sigmas, {DAY: SESSION.flat}, cutoff) == [at("10:15:01.500")]


def test_fixture_26_after_the_last_eligible_snapshot_it_waits_for_the_next_session():
    following = Session(date(2026, 11, 18))
    subject = case("15:49:00")
    result = simulator(
        cases=[subject],
        answers=[late_mismatch(subject, "15:49:01.550")],
        sessions=(SESSION, following),
    ).run()
    assert result.freezes == {M2: et_ns(following.date, "10:01:00.500")}


# --- 27-29: fees and rounding -----------------------------------------------------------


def test_fixture_27_imputed_close_fees():
    subject = case("15:47:00", bid=49.95, ask=50.00, vol=1.0)
    ticks = [tick("15:47:10", 49.98, 50.00), tick("15:49:30", 49.97, 49.99)]
    result = simulator(ticks, [subject]).run()
    p = one(result)
    assert (p.shares, p.entry, p.exit_price, p.imputed) == (40, D("50.00"), D("49.97"), True)
    account = result.accounts[(M1, name(), DAY)]
    assert account.realized == Decimal("-1.20")
    assert account.fees == p.fees == p.cost_parts()["fees"] == Decimal("0.04897528")
    assert ceil_cent(account.fees) == Decimal("0.05")
    assert account.net_pnl() == Decimal("-1.25")


def test_fixture_28_bracket_rounding_from_the_full_precision_distance():
    subject = case(bid=41.60, ask=41.64, vol=17.9)
    entry = [tick("10:15:01", 41.62, 41.64)]
    with localcontext() as context:
        context.prec = 6  # a caller's context must not matter
        sim = simulator([*entry, tick("10:16:00", 41.89, 41.91)], [subject])
        p = one(sim.run(until=at("10:16:00")))
    assert (p.entry, p.stop, p.target, p.state) == (D("41.64"), D("41.38"), D("41.90"), OPEN)
    sim = simulator([*entry, tick("10:16:00", 41.39, 41.41)], [subject])
    assert one(sim.run(until=at("10:16:00"))).state == OPEN
    for bid, reason in [(41.38, "stop"), (41.90, "target")]:
        sim = simulator([*entry, tick("10:16:00", bid, bid + 0.02)], [subject])
        assert one(sim.run(until=at("10:16:00"))).reason == reason


def test_quotes_parsed_as_decimals_compare_exactly():
    """C5 parses prices straight into Decimal; the float bracket must still compare."""
    D = Decimal
    subject = case(bid=D("49.98"), ask=D("50.02"))
    for bid, reason in [("49.95", None), ("49.94", "stop"), ("50.10", "target")]:
        ticks = [
            quote_tick(at("10:15:01"), "FAKE", D("50.00"), D("50.02")),
            quote_tick(at("10:16:00"), "FAKE", D(bid), D(bid) + D("0.02")),
        ]
        p = one(simulator(ticks, [subject]).run(until=at("10:16:00")))
        assert (p.shares, p.reason) == (39, reason)


def test_fixture_29_daily_fee_rounding():
    subject = case(bid=43.28, ask=43.30)
    result = simulator([tick("10:15:01", 43.30, 43.30)], [subject]).run()
    p = one(result)
    assert (p.shares, p.entry, p.exit_price) == (46, D("43.30"), D("43.30"))
    account = result.accounts[(M1, name(), DAY)]
    assert account.fees == Decimal("0.04103108") + Decimal("0.00897") == Decimal("0.05000108")
    assert account.net_pnl() == Decimal("-0.06")


# --- 30: comparator selection -----------------------------------------------------------


def test_fixture_30_comparator_selection():
    near = [0.1] * 7448 + [0.5] * 8798 + [0.9] * 3
    assert choose_threshold(near) == Threshold(0.5, strict=False)
    tie = [0.2] * 9000 + [0.5] * 990 + [0.8] * 10
    assert choose_threshold(tie) == Threshold(0.5, strict=True)


# --- 31: replay composition -------------------------------------------------------------


def test_fixture_31_replay_composition():
    """B1 and B4-no-news are not implemented yet; the strategies that run in §4.1 are."""
    panel = ("typesafe/jev-1.14", "cloudflare/clef-flash", "liquid/d1.2",
             "perplexity/pplx-decider-v1.2")  # fmt: skip
    copies = [replay_copy(m, ABOVE_HALF, ABOVE_HALF) for m in panel]
    assert [s.name for c in copies for s in c.strategies] == [
        n for m in panel for n in (f"{m}:no_news", "B3")
    ]
    subject = case(news_bar=False)  # no news input at all
    result = simulator(cases=[subject], copies=copies, models=panel, replay=True).run()
    assert sum(len(a.positions) for a in result.accounts.values()) == 4
    for news in (ABOVE_HALF, None):
        with pytest.raises(ValueError, match="no news strategy"):
            simulator(cases=[subject], copies=[model_copy(M1, ABOVE_HALF, news, None)],
                      replay=True)  # fmt: skip


# --- rules without a fixture of their own -----------------------------------------------


def seeds_used(monkeypatch, outcomes, **options):
    """Run B2 with replicate outcomes forced; returns (result, seeds)."""
    seeds, real = [], np.random.default_rng

    def spy(seed):
        seeds.append(seed)
        return real(seed)

    results = iter(outcomes)
    monkeypatch.setattr(strategies.np.random, "default_rng", spy)
    monkeypatch.setattr(strategies, "b2_replicate", lambda *a: next(results))
    book = QuoteBook([])
    return run_b2([], {}, {}, float("inf"), book, Costs(D(0)), **options), seeds


def test_c1_replicates_start_at_one_and_discards_use_up_their_number(monkeypatch):
    result, seeds = seeds_used(monkeypatch, [[], None, None, [], [], []], wanted=3)
    assert seeds == [20261202 + r for r in (1, 2, 3, 4, 5)]
    assert (result.accepted, result.tried) == (3, 5)


def test_c1_trying_stops_after_replicate_10000(monkeypatch):
    result, seeds = seeds_used(monkeypatch, [None] * 10_001)
    assert (seeds[0], seeds[-1], len(seeds)) == (20261203, 20271202, 10_000)
    assert (result.accepted, result.computable) == (0, False)


def test_positions_are_unaffected_by_an_execution_quote_receipt_time():
    """C6: execution quotes use exchange time only."""
    late = tick("10:15:01", 50.00, 50.02, received=at("10:30:00"))
    assert one(simulator([late], [case()]).run(until=at("10:15:01.500"))).state == OPEN
    assert positions(simulator([late], [case()]).run())[0].f == at("10:15:01.500")
