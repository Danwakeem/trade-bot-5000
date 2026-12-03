"""The plan's §4.1 "required synthetic fixtures", one test per number (fixtures 1-24).

Unless a test says otherwise: FAKE, decision at 10:15:00, Q_i 49.98 / 50.02, vol 4.0, so
an order has L = 50.02 and N = 39, and a fill at 50.02 gives S = 49.94 and T = 50.10.
"""

from decimal import Decimal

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
    news_answer,
    one,
    only_copy,
    positions,
    quote_tick,
    simulator,
    tick,
)

from tradebot import schedule as sch
from tradebot.sessions import MS, Session, et_ns
from tradebot.simulator import (
    ACTIVE,
    CANCELLED,
    CLOSED,
    CLOSING,
    FROZEN,
    MATCH,
    MISMATCH,
    OPEN,
    PENDING,
    Answer,
    Case,
)
from tradebot.strategies import NO_NEWS, Completed, b2_candidates
from tradebot.support import decidable, news_covered, snapshot_quote

ABOVE_LIMIT = tick("10:15:01.000", 50.01, 50.04)  # in force at sigma, not marketable


def filled_at_sigma(*later, **options):
    """Fill at 10:15:01.500 on the quote in force (ask 50.02): S 49.94, T 50.10."""
    ticks = [tick("10:15:01.000", 50.00, 50.02), *later]
    return simulator(ticks, [case()], **options)


def test_fixture_01_two_updates_at_one_timestamp_fill_on_the_first():
    later = [tick("10:15:04", 49.99, 50.01), tick("10:15:04", 49.97, 49.99)]
    p = one(simulator([ABOVE_LIMIT, *later], [case()]).run(until=at("10:15:04")))
    assert (p.state, p.entry, p.f, p.fill_quote) == (OPEN, D("50.01"), at("10:15:04"), later[0])


def test_fixture_02_an_invalid_update_between_valid_ones_is_skipped():
    ticks = [
        ABOVE_LIMIT,
        tick("10:15:03", 0.00, 50.01),
        tick("10:15:03", 50.03, 50.01),  # crossed
        tick("10:15:03", float("nan"), 50.01),
        tick("10:15:04", 50.00, 50.02),
    ]
    sim = simulator(ticks, [case()])
    assert one(sim.run(until=at("10:15:03"))).state == PENDING
    assert sim._book["FAKE"] == ABOVE_LIMIT
    assert one(sim.run(until=at("10:15:04"))).f == at("10:15:04")


def test_fixture_03_a_stale_in_force_quote_at_sigma_does_not_fill():
    stale = tick("10:13:31.500", 49.98, 50.00)
    p = one(simulator([stale], [case()]).run())
    assert (p.state, p.reason) == (CANCELLED, "unfilled")
    sim = simulator([stale, tick("10:16:00", 49.98, 50.00)], [case()])  # inclusive window end
    assert one(sim.run(until=at("10:16:00"))).f == at("10:16:00")
    sim = simulator([stale, tick("10:16:00.000000001", 49.98, 50.00)], [case()])
    assert one(sim.run()).state == CANCELLED


def test_fixture_04_a_stop_update_at_exactly_f_plus_300_wins_over_the_time_exit():
    p = one(filled_at_sigma(tick("10:20:01.500", 49.94, 49.96)).run())
    assert (p.state, p.reason, p.exit_price, p.g) == (CLOSED, "stop", D("49.94"), None)


def test_fixture_05_no_fresh_quote_at_the_time_exit_then_one_later():
    sim = filled_at_sigma(tick("10:22:00", 49.99, 50.01), tick("10:23:00", 50.00, 50.02))
    p = one(sim.run(until=at("10:20:01.500")))
    assert (p.state, p.reason, p.g) == (CLOSING, "time", at("10:20:01.500"))
    p = one(sim.run())
    assert (p.state, p.reason, p.exit_price, p.exit_time) == (
        CLOSED,
        "time",
        D("49.99"),
        at("10:22:00"),
    )


def test_fixture_06_no_quote_until_the_close_is_an_imputed_valuation():
    sim = filled_at_sigma(tick("10:17:00", 49.97, 49.99), tick("10:18:00", 50.01, 50.03))
    p = one(sim.run())
    assert (p.state, p.imputed, p.reason) == (CLOSED, True, "time")
    assert (p.exit_price, p.exit_time, p.duration) == (D("49.97"), SESSION.close, 300 * 1000 * MS)
    assert p.exit_quote.t == at("10:17:00")
    assert p.close_quote.t == at("10:18:00")
    assert p.cost_parts()["imputation_gap"] == 39 * Decimal("0.04")


def test_fixture_07_a_closing_position_keeps_its_reason_at_the_flat_time():
    late = case("15:49:00", quote=tick("15:48:58", 49.98, 50.02))
    sim = simulator([tick("15:49:01", 50.00, 50.02)], [late])
    p = one(sim.run(until=SESSION.flat))
    assert (p.state, p.reason, p.g) == (CLOSING, "time", at("15:54:01.500"))
    sim = simulator([tick("15:49:01", 50.00, 50.02), tick("15:55:00", 49.99, 50.01)], [late])
    p = one(sim.run())
    assert (p.state, p.reason, p.exit_price) == (CLOSED, "time", D("49.99"))


def test_fixture_07_a_closing_position_keeps_its_reason_when_the_halt_arrives():
    sim = filled_at_sigma(tick("10:22:00", 49.99, 50.01))
    sim.run(until=at("10:20:01.500"))
    account = sim.account(M1, name(), DAY)
    account.realized = Decimal("-1000.0")  # invented earlier losses, seen at the next tau
    p = one(sim.run(until=at("10:21:00")))
    assert account.halted
    assert (p.state, p.reason, p.g) == (CLOSING, "time", at("10:20:01.500"))
    p = one(sim.run())
    assert (p.state, p.reason, p.exit_price) == (CLOSED, "time", D("49.99"))


def test_fixture_08_a_halt_and_a_submission_at_the_same_boundary():
    held = case("14:01:00", symbol="HELD", bid=48.25, ask=49.00)
    new = case("14:02:00")
    ticks = [tick("14:01:01", 48.99, 49.00, "HELD"), tick("14:01:54", 48.10, 48.12, "HELD")]
    sim = simulator(ticks + [tick("14:02:01", 50.00, 50.02)], [held, new])
    sim.account(M1, name(), DAY).realized = Decimal("-960.0")
    result = sim.run(until=at("14:02:01.500"))
    assert result.accounts[(M1, name(), DAY)].halted
    assert [(p.symbol, p.state, p.reason) for p in positions(result)] == [("HELD", CLOSING, "halt")]


def test_fixture_09_a_freeze_between_kappa_and_sigma_blocks_the_submission():
    subject = case()
    answers = [
        answer(subject),
        news_answer("10:14:59.900", "10:15:00.800"),
        answer(subject, model=M2),
    ]
    sim = simulator(cases=[subject], answers=answers, copies=[only_copy(M1), only_copy(M2)])
    result = sim.run()
    assert result.freezes == {M1: at("10:15:00.800")}
    assert result.active_at[at("10:15:00.500")] == (M1, M2)  # nothing is retroactive
    assert positions(result, M1) == []
    assert len(positions(result, M2)) == 1


def test_fixture_10_an_answer_at_sigma_plus_50_ms_never_trades():
    subject = case()
    late = answer(subject, received=at("10:15:01.550"), sent=at("10:15:00.600"))
    result = simulator(cases=[subject], answers=[late]).run()
    assert result.decisions == {}
    assert positions(result) == []
    assert result.telemetry == [(at("10:15:01.550"), M1, "match", False)]
    on_time = answer(subject, received=at("10:15:01.500"), sent=at("10:15:00.600"))
    assert len(positions(simulator(cases=[subject], answers=[on_time]).run())) == 1


@pytest.mark.parametrize("sent", [None, "10:15:00.600000001"])
def test_fixture_11_an_unsent_call_is_model_local(sent):
    subject = case(ret_15m_bps=40.0)
    answers = [] if sent is None else [answer(subject, sent=at(sent), received=at("10:15:00.9"))]
    sim = simulator(cases=[subject], answers=answers, copies=[only_copy(momentum=ABOVE_HALF)])
    result = sim.run()
    assert result.sigmas == {(DAY, "FAKE"): [at("10:15:01.500")]}  # still in support
    assert positions(result) == []
    assert len(result.positions(M1, "B3")) == 1


def test_fixture_11_a_call_sent_at_exactly_kappa_plus_100_ms_counts():
    subject = case()
    sent = answer(subject, sent=at("10:15:00.600"), received=at("10:15:00.900"))
    assert len(positions(simulator(cases=[subject], answers=[sent]).run())) == 1


def test_fixture_12_a_bar_received_exactly_at_kappa_counts():
    tau, kappa = at("10:15:00"), at("10:15:00.500")
    quote = tick("10:14:59", 49.98, 50.02)

    def check(received):
        return decidable(
            tau, kappa, bar_exists=True, bar_received=received, quote=quote, features_defined=True
        )

    assert check(kappa)
    assert not check(kappa + 1)


def test_fixture_13_a_news_disconnect_inside_the_lookback_removes_support():
    tau = at("10:15:00")
    broken = [(at("08:55"), at("09:30")), (at("09:31"), None)]
    assert not news_covered(SESSION, tau, broken)
    assert news_covered(SESSION, tau, [(at("08:55"), None)])
    assert news_covered(SESSION, at("10:31"), broken)  # connected throughout [09:31, 10:31]
    assert not news_covered(SESSION, tau, [(at("08:55"), tau)])  # closed at tau
    subject = case(news_covered=news_covered(SESSION, tau, broken))
    assert positions(simulator(cases=[subject]).run()) == []
    for options in ({"news_entitled": False}, {"replay": True}):
        assert len(positions(simulator(cases=[subject], **options).run())) == 1


def test_fixture_14_a_late_received_quote_at_tau_is_not_the_snapshot_quote():
    tau, kappa = at("10:15:00"), at("10:15:00.500")
    early = tick("10:14:58", 49.98, 50.02, received=at("10:14:58.100"))
    late = tick("10:15:00", 50.10, 50.14, received=at("10:15:00.500000001"))
    quote = snapshot_quote([early, late], "FAKE", tau, kappa)
    assert quote == early
    p = one(simulator([early, late], [case(quote=quote)]).run())
    assert (p.limit, p.shares) == (D("50.02"), 39)


@pytest.mark.parametrize("bid,state", [(49.99, OPEN), (49.90, CLOSED)])
def test_fixture_15_the_second_update_sees_the_position_the_first_one_opened(bid, state):
    # L = 50.05 and D = 0.08 as in appendix A3''.
    subject = case(bid=50.01, ask=50.05)
    ticks = [
        tick("10:15:01", 50.04, 50.06),
        tick("10:15:10", 49.98, 50.00),
        tick("10:15:10", bid, 50.20),
    ]
    p = one(simulator(ticks, [subject]).run(until=at("10:15:10")))
    assert (p.entry, p.stop, p.target, p.f) == (D("50.00"), D("49.92"), D("50.08"), at("10:15:10"))
    assert p.state == state
    if state == CLOSED:
        assert (p.reason, p.exit_price, p.exit_time) == ("stop", D("49.90"), at("10:15:10"))


def test_fixture_16_an_immediate_fill_with_no_further_updates():
    p = one(filled_at_sigma().run())
    assert p.f == p.sigma == at("10:15:01.500") > p.fill_quote.t
    assert (p.imputed, p.exit_price, p.exit_quote) == (True, 50.00, p.fill_quote)


def test_fixture_17_an_eligible_mismatch_freezes_at_receipt():
    subject = case()
    wrong = answer(subject, kind=MISMATCH)
    result = simulator(cases=[subject], answers=[wrong]).run()
    assert result.freezes == {M1: wrong.received}
    assert positions(result) == []


def test_fixture_17_an_ineligible_mismatch_freezes_at_the_next_snapshot():
    first, second = case("10:15:00"), case("10:16:00", symbol="FAKF")
    wrong = answer(first, kind=MISMATCH, received=at("10:15:01.550"), sent=at("10:15:00.600"))
    sim = simulator(cases=[first, second], answers=[wrong, answer(second)])
    assert sim.run(until=at("10:16:00.499999999")).status[M1] == ACTIVE
    result = sim.run()
    assert result.freezes == {M1: at("10:16:00.500")}
    assert result.status[M1] == FROZEN
    assert result.active_at[at("10:15:00.500")] == (M1, M2)
    assert result.active_at[at("10:16:00.500")] == (M2,)  # applied before the dispatch
    assert positions(result) == []


def test_fixture_22_a_later_deferred_freeze_never_moves_an_effective_one():
    deferred = news_answer("10:14:58.000", "10:15:00.100")  # 2.1 s latency: ineligible
    eligible = news_answer("10:15:00.000", "10:15:00.300")
    cases = [case("10:14:00"), case("10:15:00", symbol="FAKF")]
    sim = simulator(cases=cases, answers=[deferred, eligible])
    assert sim.run(until=at("10:15:00.100")).freezes == {}
    result = sim.run()
    assert result.freezes == {M1: at("10:15:00.300")}  # A, not B = 10:15:00.500
    cutoff = result.cutoff(M1)
    options = {(DAY, "FAKF"): result.sigmas[(DAY, "FAKF")]}
    before = {(DAY, "FAKE"): result.sigmas[(DAY, "FAKE")]}
    flats = {DAY: SESSION.flat}
    trade = Completed(DAY, "FAKE", at("10:14:01.500"), 60 * 1000 * MS)
    assert b2_candidates(trade, before, flats, cutoff) == [at("10:14:01.500")]
    trade = Completed(DAY, "FAKF", at("10:15:01.500"), 60 * 1000 * MS)
    assert b2_candidates(trade, options, flats, cutoff) == []


# --- fixtures 18-21, 23, 24: when M1 is sealed and when the test runs -------------------

SHADOW = sch.SessionState(shadow=True)
MODELS = ("a", "b", "c", "d")
D60_CLOSE, M0_AT = 6000, 10


def ready_at(k):
    """A counting function whose single strategy meets both minimums at session `k`."""
    return lambda number: {"z": sch.Progress(300 if number >= k else 299, 20)}


def simulated_counts(number: int):
    """Counts from a simulation, from scratch, of the first `number` invented sessions."""
    days = [Session(DAY.replace(day=17 + n)) for n in range(number)]
    cases, answers, ticks = [], [], []
    for session in days:
        quote = quote_tick(et_ns(session.date, "10:14:58"), "FAKE", 49.98, 50.02)
        subject = Case(session.date, 44, "FAKE", quote, 4.0, written_at=session.kappa(44) + 1)
        kappa = session.kappa(subject.i)
        cases.append(subject)
        answers.append(Answer(kappa + 600 * MS, kappa, 0, M1, MATCH, 0.9, subject.key, NO_NEWS))
        ticks.append(quote_tick(et_ns(session.date, "10:15:01"), "FAKE", 50.00, 50.02))
    result = simulator(ticks, cases, answers, sessions=days).run()
    return {name(): sch.Progress(len(result.completed(M1, name())), number)}


def test_fixture_18_evaluations_queue_without_m2_and_give_the_same_counts_later():
    sessions = [SHADOW] * 4
    on_time = [
        sch.readiness(sessions, closed, m2=True, evaluate=simulated_counts)
        for closed in range(1, 5)
    ]
    assert sch.readiness(sessions, 4, m2=False, evaluate=simulated_counts).evaluated == ()
    order = []

    def recording(number):
        order.append(number)
        return simulated_counts(number)

    late = sch.readiness(sessions, 4, m2=True, evaluate=recording)
    assert order == [1, 2, 3, 4] == list(late.evaluated)
    assert late.counts == on_time[-1].counts
    assert [late.counts[k] for k in range(1, 5)] == [
        run.counts[k + 1] for k, run in enumerate(on_time)
    ]
    assert late.counts[4][name()].trades == 4


@pytest.mark.parametrize(
    "d60",
    [sch.SessionState(shadow=False), sch.SessionState(shadow=True)],
    ids=["non-shadow", "outage"],  # an outage session downloads normally and has no cases
)
def test_fixture_19_d60_triggers_the_run_on_any_kind_of_session(d60):
    sessions = [SHADOW] * 59 + [d60] + [SHADOW] * 5
    result = sch.readiness(sessions, 65, m2=True, evaluate=ready_at(999))
    assert result.trigger == 60
    assert result.evaluated[-1] == 60
    assert result.statuses == {"z": sch.DEADLINE_SHORT}


def test_fixture_20_a_download_incomplete_for_five_more_sessions_is_excluded():
    never = sch.SessionState(shadow=True, completed_on_retry=None)
    retried = sch.SessionState(shadow=True, completed_on_retry=3)
    sessions = [never, retried] + [SHADOW] * 8
    assert sch.download_status(never, 1, 5) is None
    assert sch.download_status(never, 1, 6) is False  # excluded
    assert sch.download_status(retried, 2, 4) is None
    assert sch.download_status(retried, 2, 5) is True  # included
    assert sch.download_status(sch.SessionState(True, 6), 1, 99) is False
    assert sch.readiness(sessions, 5, m2=True, evaluate=ready_at(99)).evaluated == ()
    assert sch.readiness(sessions, 6, m2=True, evaluate=ready_at(99)).evaluated == tuple(
        range(1, 7)
    )


def seal(records, now, news_entitled=True):
    return sch.seal_m1(
        MODELS, records, now=now, d60_close=D60_CLOSE, m0_at=M0_AT, news_entitled=news_entitled
    )


def test_fixture_21_m1_sealed_by_completion():
    records = {m: (100 + n, "fit") for n, m in enumerate(MODELS)}
    assert seal(records, 102) is None
    sealed = seal(records, 5000)
    assert (sealed.at, set(sealed.entries.values())) == (103, {"fit"})


def test_fixture_21_m1_sealed_by_the_deadline():
    records = {"a": (100, "fit"), "b": (D60_CLOSE + 1, "fit")}
    assert seal(records, D60_CLOSE - 1) is None
    for now in (D60_CLOSE, D60_CLOSE + 100):  # a later record changes nothing
        sealed = seal(records, now)
        assert sealed.at == D60_CLOSE
        assert sealed.entries == {"a": "fit"} | dict.fromkeys("bcd", sch.NOT_FITTED)


def test_fixture_21_m1_sealed_at_m0_when_there_is_no_news_entitlement():
    sealed = seal({}, M0_AT, news_entitled=False)
    assert sealed.at == M0_AT
    assert sealed.entries == dict.fromkeys(MODELS, sch.NO_NEWS_DATA)


def test_fixture_23_m2_before_m1():
    result = sch.readiness([SHADOW] * 25, 25, m2=True, evaluate=ready_at(20))
    assert result.trigger == 20  # evaluations ran with no M1
    assert not sch.can_run(m0=True, m2=True, trigger=20, m1=seal({}, 25))
    records = {m: (500, "fit") for m in MODELS}
    assert sch.can_run(m0=True, m2=True, trigger=20, m1=seal(records, 500))


def test_fixture_24_the_sample_fixed_at_session_40_while_m1_is_pending():
    evaluated = []

    def counting(number):
        evaluated.append(number)
        return ready_at(40)(number)

    result = sch.readiness([SHADOW] * 60, 60, m2=True, evaluate=counting)
    assert result.trigger == 40
    assert evaluated[-1] == 40  # no readiness evaluation after session 40
    assert seal({}, D60_CLOSE - 1) is None
    m1 = seal({}, D60_CLOSE)
    assert m1.entries == dict.fromkeys(MODELS, sch.NOT_FITTED)
    assert sch.can_run(m0=True, m2=True, trigger=result.trigger, m1=m1)
