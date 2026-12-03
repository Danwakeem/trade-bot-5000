"""Fixtures 25-31 of plan version 1.1 (§4.1 rules C1-C7), one test or group per number."""

import math
from datetime import date
from decimal import Decimal, Inexact, localcontext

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
    only_copy,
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
    MATCH,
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
    a_symbols = [f"SYA{n}" for n in range(1, 6)]
    b_symbols = [f"SYB{n}" for n in range(1, 6)]
    early = case("10:15:00", symbol="SYB1", bid=44.41, ask=44.43, vol=0.0)
    held = [
        case("15:46:00", symbol=s, quote=quote_tick(at("15:46:00"), s, "49.99", "50.00"), vol=357.7)
        for s in a_symbols + b_symbols
    ]
    ticks = [
        tick("10:15:01", 44.42, 44.43, "SYB1"),
        tick("10:20:00", 44.44, 44.46, "SYB1"),
    ]
    seconds = range(at("15:46:01"), at("15:50:57") + 1, SEC)
    for symbol in a_symbols + b_symbols:
        ticks += [quote_tick(t, symbol, "49.99", "50.00") for t in seconds]
        bid = 44.99 if symbol == "SYB5" else 45.00
        ticks.append(tick("15:50:58", bid, 45.02, symbol))
    answers = [answer(c, model=M1) for c in held if c.symbol in a_symbols]
    answers += [answer(c, model=M2) for c in [early, *held] if c.symbol in b_symbols]
    a, b = ModelStrategy(M1, False, ABOVE_HALF), ModelStrategy(M2, False, ABOVE_HALF)
    sim = simulator(ticks, [early, *held], answers, [Copy("one", None, (a, b))])
    result = sim.run(until=at("15:46:01.500"))
    accounts = [result.accounts[("one", s.name, DAY)] for s in (a, b)]
    (first, *rest) = accounts[1].positions
    assert (first.shares, first.entry, first.exit_price) == (45, D("44.43"), D("44.44"))
    assert (first.reason, accounts[1].fees) == ("time", D("0.04119588") + D("0.008775"))
    for p in [*accounts[0].positions, *rest]:
        assert (p.shares, p.entry, p.f) == (40, D("50.00"), at("15:46:01.500"))
        assert (p.stop, p.target) == (D("44.00"), D("56.00"))
    assert repr(1.5 * (math.sqrt(5.0) * 357.7 / 10000.0) * 50.0) == "5.99881136663756"

    for minute in (47, 48, 49, 50):
        tau = at(f"15:{minute}:00")
        sim.run(until=tau)
        assert [sim.day_pnl(x, tau) for x in accounts] == [D("-2.00"), D("-1.59997088")]
    sim.run(until=at("15:50:59"))
    assert not any(x.halted for x in accounts)
    assert [p.state for x in accounts for p in x.live()] == [OPEN] * 10

    tau = at("15:51:00")
    assert [sim.day_pnl(x, tau) for x in accounts] == [D("-1000.00"), D("-999.99997088")]
    sim.run(until=tau)
    assert [x.halted for x in accounts] == [True, False]
    at_risk = accounts[0].positions
    assert {(p.state, p.reason, p.exit_price, p.exit_time) for p in at_risk} == {
        (CLOSED, "halt", D("45.00"), tau)
    }
    assert [p.state for p in accounts[1].live()] == [OPEN] * 5


# --- 26: deferred freeze at a scheduled snapshot ----------------------------------------


def late_mismatch(subject, received: str) -> Answer:
    kappa = SESSION.kappa(subject.i)
    return Answer(at(received), kappa + 100_000_000, 0, M2, MISMATCH, None, subject.key, "no_news")


def test_fixture_26_a_deferred_freeze_ignores_bot_uptime():
    subject = case("10:15:00")
    offline = [case(f"10:{m}:00", symbol="FAKF", computed=False) for m in range(16, 20)]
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
    assert repr(1.5 * (math.sqrt(5.0) * 17.9 / 10000.0) * 41.64) == "0.2500000025156"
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
        sim = simulator([*entry, tick("10:16:00", bid, round(bid + 0.02, 2))], [subject])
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


# --- 32: price-response causality -------------------------------------------------------


def scenario(sent, received, *, kind=MATCH, score=0.55, **flags):
    """Model 1's response to the 10:15 case of FAKE, which B3 also signals on."""
    subject = case(ret_15m_bps=40.0, **flags)
    given = Answer(
        at(received), at(sent), 0, M1, kind, score if kind == MATCH else None, subject.key,
        "no_news",
    )  # fmt: skip
    copies = [only_copy(momentum=ABOVE_HALF)]
    result = simulator(cases=[subject], answers=[given], copies=copies).run()
    admitted = {s: len(result.positions(M1, s)) for s in (name(), "B3")}
    return result, admitted, result.telemetry[0][3]


@pytest.mark.parametrize("sent,received", [("10:15:00.300", "10:15:00.400"),
                                           ("10:15:00.500", "10:15:00.500")])  # fmt: skip
def test_fixture_32_a_response_before_dispatch_is_ineligible(sent, received):
    result, admitted, eligible = scenario(sent, received)
    assert not eligible and result.decisions == {} and admitted[name()] == 0


def test_fixture_32_a_receipt_at_sigma_trades_at_that_sigma():
    result, admitted, eligible = scenario("10:15:00.550", "10:15:01.500")
    (position,) = result.positions(M1, name())
    assert eligible and position.sigma == at("10:15:01.500")


def test_fixture_32_a_bot_down_at_kappa_dispatched_nothing():
    result, admitted, eligible = scenario("10:15:00.520", "10:15:01.000", computed=False)
    assert not eligible and result.decisions == {}
    assert admitted == {name(): 0, "B3": 0} and result.sigmas == {}


@pytest.mark.parametrize("written", ["10:15:01.501", "10:15:01.500", None])
def test_fixture_32_a_late_record_commit_is_an_outage(written):
    written_at = None if written is None else at(written)
    result, admitted, eligible = scenario("10:15:00.520", "10:15:01.000", written_at=written_at)
    assert eligible and list(result.decisions.values()) == [{(M1, "no_news"): 0.55}]
    assert admitted == {name(): 0, "B3": 0} and result.sigmas == {}


def test_fixture_32_a_commit_returning_before_sigma_is_not_an_outage():
    """The completion entry may be written after sigma (10:15:01.700): only the return
    stamp reaches the simulator.
    """
    result, admitted, eligible = scenario(
        "10:15:00.520", "10:15:01.000", written_at=at("10:15:01.499")
    )
    assert eligible and admitted == {name(): 1, "B3": 1}
    assert result.sigmas == {(DAY, "FAKE"): [at("10:15:01.500")]}


def test_a_commit_just_before_sigma_is_not_an_outage():
    _, admitted, _ = scenario("10:15:00.520", "10:15:01.000", written_at=at("10:15:01.499999999"))
    assert admitted == {name(): 1, "B3": 1}


def test_fixture_32_an_early_mismatch_freezes_before_that_snapshots_dispatch():
    result, admitted, eligible = scenario("10:15:00.300", "10:15:00.400", kind=MISMATCH)
    kappa = at("10:15:00.500")
    assert not eligible and result.freezes == {M1: kappa}
    assert result.active_at[kappa] == (M2,)
    assert admitted == {name(): 0, "B3": 0}


@pytest.mark.parametrize("change", ["frozen model", "unlisted model", "news variant"])
def test_only_a_dispatched_call_can_be_answered(change):
    subject = case()
    options = {}
    given = answer(subject, variant="news" if change == "news variant" else "no_news")
    if change == "frozen model":
        options["models"] = {M1: "not tested"}
    if change == "unlisted model":
        options["models"] = (M2,)
    result = simulator(cases=[subject], answers=[given], **options).run()
    assert result.decisions == {} and result.telemetry[0][3] is False


# --- eligibility is keyed on the exact call dispatched ----------------------------------

VARIANTS = ["no_news", "news", None, "typo", ""]


def dispatched(news_bar, replay):
    return {"no_news"} | ({"news"} if news_bar and not replay else set())


@pytest.mark.parametrize("kind", [MATCH, MISMATCH])
@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize("news_bar", [False, True])
@pytest.mark.parametrize("variant", VARIANTS)
def test_only_the_dispatched_variant_is_eligible(variant, news_bar, replay, kind):
    """The variant under test answers first; the no-news answer always passes."""
    subject = case(news_bar=news_bar)
    first = answer(subject, 0.9, variant=variant, kind=kind, received=at("10:15:00.900"))
    good = answer(subject, 0.9, received=at("10:15:01.100"), order=1)
    given = [first] if variant == "no_news" else [first, good]
    result = simulator(cases=[subject], answers=given, replay=replay).run()
    eligible = variant in dispatched(news_bar, replay)
    assert result.telemetry[0] == (at("10:15:00.900"), M1, kind, eligible)
    if kind == MISMATCH:
        # Eligible: frozen at receipt. Otherwise deferred to the next scheduled kappa.
        when = at("10:15:00.900") if eligible else at("10:16:00.500")
        assert result.freezes == {M1: when}
        trades = 0 if eligible else (0 if variant == "no_news" else 1)
    else:
        assert result.freezes == {}
        recorded = set(result.decisions.get(subject.key, {}))
        assert recorded == {(M1, v) for v in {variant, "no_news"} if v in dispatched(
            news_bar, replay)}  # fmt: skip
        trades = 1
    assert len(positions(result)) == trades


@pytest.mark.parametrize("variant", [None, "typo"])
@pytest.mark.parametrize("news_bar", [False, True])
def test_an_unknown_variant_mismatch_never_suppresses_the_dispatched_call(variant, news_bar):
    subject = case(news_bar=news_bar)
    bad = answer(subject, variant=variant, kind=MISMATCH, received=at("10:15:00.900"))
    given = [bad, answer(subject, order=1)]
    result = simulator(cases=[subject], answers=given).run()
    assert len(positions(result)) == 1
    assert result.freezes == {M1: at("10:16:00.500")}


def test_with_no_news_entitlement_no_with_news_call_is_dispatched():
    subject = case(news_bar=True)
    given = [answer(subject, variant="news")]
    result = simulator(cases=[subject], answers=given, news_entitled=False).run()
    assert result.decisions == {} and result.telemetry[0][3] is False


# --- inexact results stop the run (rule C5) ----------------------------------------------


def test_an_inexact_sum_stops_instead_of_rounding():
    with pytest.raises(Inexact):
        Costs(D("1e-60")).sell_fees(DAY, 1, D("1"))
    sim = simulator([tick("10:15:01", 50.00, 50.02)], [case()])
    sim.run(until=at("10:15:01.500"))
    sim.account(M1, name(), DAY).realized = D("1e-60")
    with pytest.raises(Inexact):
        sim.run()


def test_the_listed_rounding_points_still_round():
    assert ceil_cent(D("0.05000108")) == D("0.06")
    assert (D(1) / D(3)).adjusted() == -1  # the caller's own context is untouched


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
