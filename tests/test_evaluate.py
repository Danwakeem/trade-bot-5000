"""T-0012: sealed shadow sessions through the simulator. Synthetic data only."""

import ast
import hashlib
import itertools
import json
import logging
import math
import os
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from plan_helpers import World, outcome, price_reply, write_m0
from sim_helpers import D, case, simulator, tick
from study_helpers import (
    CALENDAR,
    DAYS,
    JEV,
    LATER,
    NOW,
    SYMBOL,
    SYMBOLS,
    Study,
    index,
    instant,
    no_b4,
)

from tradebot import afterclose, b4, evaluate, ledger, provisional, sealed, status, store
from tradebot import schedule as sch
from tradebot.afterclose import after_close
from tradebot.costs import Costs
from tradebot.decision import PINNED_MODELS
from tradebot.features import PLAN_FEATURES
from tradebot.gate import GateError, authorize, manifest_hash
from tradebot.sessions import MS, SEC, Session, et_ns
from tradebot.shadowlog import ShadowLog
from tradebot.simulator import CLOSED
from tradebot.strategies import Hold, b1_daily, b1_hold
from tradebot.support import Tick

DAY = DAYS[0]
FREE = Costs(cat_per_share=Decimal(0))
SESSIONS = evaluate.calendar_sessions(CALENDAR)
INSTANT = store.to_ns(NOW)
Z = f"{JEV}:no_news"
REPO = Path(__file__).parents[1]
BAR = 45


def simulate(study):
    return evaluate.simulate(study.permit, SESSIONS, INSTANT, FREE, SYMBOLS)


@pytest.fixture(autouse=True)
def home(tmp_path_factory, monkeypatch):
    """Every test writes the founder's file under a home of its own, never the real one."""
    folder = tmp_path_factory.mktemp("home").resolve()
    monkeypatch.setenv("HOME", str(folder))
    return folder


def run(study, replicates=5, now=NOW):
    """The whole command on synthetic data; returns (output lines, readiness, page file)."""
    lines, page = [], provisional.default_path()
    code = evaluate.evaluate(
        study.root, CALENDAR, now, lines.append, SYMBOLS, replicates=replicates
    )
    assert code == 0
    readiness = json.loads((study.paths.shadow / "readiness.json").read_text())
    return lines, readiness, page


def trades(readiness, name=Z):
    model, variant = name.rsplit(":", 1)
    (row,) = [s for s in readiness["strategies"] if (s["model"], s["variant"]) == (model, variant)]
    return row


# --- sealed log to trades ----------------------------------------------------------------


def test_appendix_a3_and_a4_from_the_sealed_log_to_the_trade(tmp_path):
    study = Study(tmp_path)
    study.session()
    ev = simulate(study)
    assert ev.statuses[DAY].status == sealed.SAMPLE
    for name in (Z, f"{JEV}:news"):  # not a news bar: the news strategy uses no-news
        (p,) = ev.result.positions(JEV, name)
        assert (p.state, p.limit, p.shares) == (CLOSED, D("50.02"), 39)
        assert (p.f, p.entry) == (et_ns(DAY, "10:15:04"), D("50.02"))
        assert (p.stop, p.target) == (D("49.94"), D("50.10"))
        assert (p.reason, p.exit_time, p.exit_price) == (
            "stop", et_ns(DAY, "10:20:04"), D("49.94")
        )  # fmt: skip
        assert ev.result.accounts[JEV, name, DAY].net_pnl() == D("-3.17")
        assert ev.qualifying(JEV, name) == [p]
    assert ev.result.positions(JEV, "B3") == []
    assert ev.result.positions(PINNED_MODELS[1], f"{PINNED_MODELS[1]}:no_news") == []


def test_appendix_a6_fixture_27_an_imputed_close_on_a_day_that_fails_coverage(tmp_path):
    study = Study(tmp_path)
    ledger = [
        ("15:47:10.000", "49.98", "50.00"),
        ("15:49:30.000", "49.97", "49.99"),
        ("15:52:03.000", "50.01", "50.03"),
    ]
    study.session(
        signals=("15:47:00",), ledger=ledger, quote=("49.95", "50.00"), quotes_until="15:47:00"
    )
    ev = simulate(study)
    (p,) = ev.result.positions(JEV, Z)
    assert (p.shares, p.entry, p.stop, p.target) == (40, D("50.00"), D("49.90"), D("50.10"))
    assert (p.imputed, p.reason, p.exit_price, p.duration) == (True, "time", D("49.97"), 300 * SEC)
    assert ev.result.accounts[JEV, Z, DAY].net_pnl() == D("-1.25")
    # q_X(F) is not fresh: simulated, but not a sample day, so not a qualifying trade
    assert ev.statuses[DAY].status == sealed.NOT_SAMPLE and ev.qualifying(JEV, Z) == []


def test_prices_come_back_from_disk_as_the_decimals_they_were(tmp_path):
    exact = "50.0000000000000000000000001"
    study = Study(tmp_path)
    study.session(quote=("49.98", exact), ledger=[("10:15:01.000", "50.00", exact)])
    ((t, ticks),) = [
        g for g in sealed.stream_ticks(study.paths, "sip", [DAY], SYMBOLS)
        if g[0] == et_ns(DAY, "10:15:01")
    ]  # fmt: skip
    assert str(ticks[0].ask) == exact and isinstance(ticks[0].bid, Decimal)
    quotes = sealed.SymbolQuotes(study.paths, "sip", DAY, SYMBOL)
    assert str(quotes.at(et_ns(DAY, "10:15:02")).ask) == exact
    (p,) = simulate(study).result.positions(JEV, Z)
    assert str(p.limit) == exact and p.entry == Decimal(exact)


def test_b3_trades_in_each_models_copy(tmp_path):
    study = Study(tmp_path)
    study.session(models=(), features={"10:15:00": {"ret_15m_bps": 20.0}})
    ev = simulate(study)
    for model in PINNED_MODELS:
        (p,) = ev.result.positions(model, "B3")
        assert p.state == CLOSED
        assert ev.result.positions(model, f"{model}:no_news") == []


def test_a_news_bar_is_per_model_and_needs_that_models_news_answer(tmp_path):
    study = Study(tmp_path)
    study.session(models=(), news_bar=True)  # a news bar for every model, no answers yet
    i = index(DAY, "10:15:00")
    study.add("calls", study.call(DAY, i, JEV, "no_news", 0.9))
    ev = simulate(study)
    assert len(ev.result.positions(JEV, Z)) == 1
    assert ev.result.positions(JEV, f"{JEV}:news") == []  # no-news never replaces it (C7)


def test_the_simulator_takes_each_models_own_news_bars():
    subject = case(news_models=frozenset({"typesafe/jev-1.14"}))
    assert subject.is_news_bar("typesafe/jev-1.14")
    assert not subject.is_news_bar("cloudflare/clef-flash")
    assert case(news_bar=True).is_news_bar("cloudflare/clef-flash")


def test_streamed_ticks_give_exactly_what_held_ticks_give():
    ticks = [
        tick("10:15:01.000", 50.00, 50.02),
        tick("10:15:04", 50.09, 50.11),
        tick("10:15:04", 49.90, 49.99),  # same time, API order: stops here
        tick("10:25:00", 49.00, 49.02),
    ]
    cases = [case(), case("10:30:00")]
    held = simulator(ticks, cases).run()
    groups = [(ticks[0].t, ticks[:1]), (ticks[1].t, ticks[1:3]), (ticks[3].t, ticks[3:])]
    streamed = simulator((), cases, stream=iter(groups)).run()
    assert streamed.accounts.keys() == held.accounts.keys()
    for key, account in held.accounts.items():
        assert streamed.accounts[key].positions == account.positions
    with pytest.raises(ValueError, match="increasing"):
        simulator((), cases, stream=iter(groups[::-1])).run()


def test_what_the_real_recorder_writes_loads_back(tmp_path):
    """The shadow runner's own rows, then the real seal, through to a trade."""
    world = World(tmp_path)
    day = world.session.day
    world.connect_news()
    at = world.session.tau(BAR) - timedelta(minutes=5)
    world.headline(at)
    world.judge(at, JEV)  # a news bar for this model only
    world.market(BAR)
    jobs = world.snapshot(BAR)
    for job in jobs:
        up = 0.9 if job.variant == "news" or job.model != JEV else 0.1
        world.runner.on_result(job, outcome(job, price_reply(job.model, up=up)))
    world.runner.finalize(BAR)
    world.recorder.flush()
    world.log.close()
    write_m0(tmp_path, no_b4())
    study = Study.__new__(Study)
    study.root, study.permit = tmp_path, authorize(tmp_path, smoke=False)
    study.paths = study.permit.paths
    evaluate.initialise(tmp_path)
    calendar = [world.session]
    study.quotes(day, [], calendar, background=("100.00", "100.02"))
    log = ShadowLog(study.permit)
    after_close(
        study.permit, world.session, calendar, None, log, NOW + timedelta(days=30),
        symbols=SYMBOLS, report=lambda line: None,
    )  # fmt: skip
    log.close()

    sessions = evaluate.calendar_sessions(calendar)
    later = store.to_ns(NOW + timedelta(days=30))
    ev = evaluate.simulate(study.permit, sessions, later, FREE, SYMBOLS)
    assert ev.statuses[day].status == sealed.NOT_SAMPLE  # one case of 349 in support
    assert ev.result.positions(JEV, Z) == []  # its no-news score is 0.1
    for name in (f"{JEV}:news", f"{PINNED_MODELS[1]}:no_news", f"{PINNED_MODELS[1]}:news"):
        (p,) = ev.result.positions(name.rsplit(":", 1)[0], name)
        assert (p.state, p.reason, p.limit, p.entry) == (CLOSED, "time", D("100.02"), D("100.02"))
        assert p.f == store.to_ns(world.session.sigma(BAR))
        assert ev.qualifying(name.rsplit(":", 1)[0], name) == []  # not a sample day
    spent = ev.cost[day][JEV]
    assert spent["headline"] == 0.000012 and set(spent["news"]) == {(BAR, "AAPL")}


# --- seals, hashes and outages -----------------------------------------------------------


def test_an_entry_written_after_the_seal_does_not_exist(tmp_path):
    study = Study(tmp_path)
    study.session(commit_ms=1000)  # a stamp AT sigma: an outage
    late = {"run_id": "r1", "session": DAY.isoformat(), "i": index(DAY, "10:15:00")}
    kappa = Session(DAY).kappa(late["i"])
    study.add("snapshot_commits", late | {"committed_at": instant(kappa)})
    ev = simulate(study)
    assert ev.result.positions(JEV, Z) == []
    assert ev.statuses[DAY].status == sealed.NOT_SAMPLE  # no case in support


def tamper(study, day=DAY):
    path = afterclose.seal_path(study.paths, day)
    path.write_bytes(path.read_bytes().replace(b'"r1",30,', b'"r1",31,', 1))


def sha_of(study, day=DAY):
    return sealed.evidence(study.paths, day).sha256


def test_a_sealed_log_that_does_not_match_its_hash_excludes_but_does_not_resolve(tmp_path):
    study = Study(tmp_path)
    study.session()
    tamper(study)  # before it is first seen; after-close has made no retry
    ev = simulate(study)
    assert (ev.statuses[DAY].status, ev.statuses[DAY].resolved) == (sealed.MISMATCHED, False)
    assert ev.result.positions(JEV, Z) == [] and ev.sample_days() == []
    study.m2()
    _, readiness, _ = run(study)
    assert readiness["evaluated_through_session"] == 0
    assert trades(readiness)["trades"] == trades(readiness)["sample_days"] == 0


def test_the_final_check_is_a_typed_integrity_failure(tmp_path):
    study = Study(tmp_path)
    study.session()
    sha = sha_of(study)
    sealed.check_final(study.paths, DAY, sha)
    with pytest.raises(sealed.IntegrityFailure, match="integrity failure"):
        sealed.check_final(study.paths, DAY, "0" * 64)
    tamper(study)
    with pytest.raises(sealed.IntegrityFailure):
        sealed.check_final(study.paths, DAY, sha)
    afterclose.seal_path(study.paths, DAY).unlink()  # a lost file is a mismatch too
    with pytest.raises(sealed.IntegrityFailure):
        sealed.check_final(study.paths, DAY, sha)
    afterclose.summary_path(study.paths, DAY).unlink()
    with pytest.raises(sealed.IntegrityFailure):
        sealed.check_final(study.paths, DAY, sha)


def test_a_hash_consistent_seal_with_a_duplicate_key_is_not_read(tmp_path):
    study = Study(tmp_path)
    study.session()
    seal = afterclose.seal_path(study.paths, DAY)
    seal.write_bytes(b'{"entries":[],' + seal.read_bytes()[1:])
    record = afterclose.summary_path(study.paths, DAY)
    new = hashlib.sha256(seal.read_bytes()).hexdigest()
    store.write_json(
        study.permit, record, json.loads(record.read_text()) | {"completion_log_sha256": new}
    )
    with pytest.raises(afterclose.SealError):
        afterclose.sealed_completions(study.paths, DAY)
    assert simulate(study).statuses[DAY].status == sealed.MISMATCHED


def unsealable_record(day=DAY):
    return {
        "session": day.isoformat(), "completion_log_sha256": None,
        "retried_after": [d.isoformat() for d in (DAYS + LATER)[1:6]],
        "download_complete": False, "seal_ok": False, "execution_ok": False,
        "support_ok": False, "sample_day": False, "resolved": True, "completed": False,
        "unsealable": True,
    }  # fmt: skip


def test_an_unsealable_session_is_excluded(tmp_path):
    study = Study(tmp_path)
    study.session(seal=False)
    record = afterclose.summary_path(study.paths, DAY)
    store.write_json(study.permit, record, unsealable_record())
    ev = simulate(study)
    status = ev.statuses[DAY]
    assert (status.status, status.resolved, status.entries) == (sealed.UNSEALABLE, True, None)
    assert ev.result.positions(JEV, Z) == [] and ev.sample_days() == []


def test_readiness_runs_in_session_order_and_waits_on_an_unresolved_session(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.session(DAYS[1], seal=False)
    study.session(DAYS[2])
    # Only day 1 and day 3 have records: day 2's job never ran.
    study.m2()
    with pytest.raises(GateError, match=status.NO_COVERAGE):
        run(study, now=after(DAYS[2]))
    (done,) = book(study).evaluations()  # session 1's evaluation stands
    assert done["number"] == 1 and trades(done)["trades"] == 1
    assert "strategies" not in json.loads(checkpoint_path(study).read_text())  # no counts
    assert not provisional.default_path().exists()


def test_official_counts_are_zero_while_the_first_session_is_unresolved(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.session(DAYS[1])
    sealing_form(study, DAYS[0])  # after-close sealed day 1 and has not finished
    study.m2()
    _, readiness, _ = run(study, now=after(DAYS[1]))
    assert readiness["official"] and readiness["evaluated_through_session"] == 0
    assert all(s["trades"] == s["sample_days"] == 0 for s in readiness["strategies"])
    assert DAYS[1] not in book(study).sessions()  # not judged before its turn


def sealing_form(study, day):
    path = afterclose.summary_path(study.paths, day)
    record = json.loads(path.read_text())
    keep = ("session", "completion_log_sha256", "retried_after")
    store.write_json(study.permit, path, {k: record[k] for k in keep})


def test_trades_accumulate_session_by_session(tmp_path):
    study = Study(tmp_path)
    for day in DAYS:
        study.session(day)
    study.m2()
    _, readiness, _ = run(study)
    assert readiness["evaluated_through_session"] == 3 and readiness["trigger_session"] is None
    assert (trades(readiness)["trades"], trades(readiness)["sample_days"]) == (3, 3)
    ev = simulate(study)
    assert [ev.progress(n)[Z].trades for n in (1, 2, 3)] == [1, 2, 3]


# --- M0, M2 and identity -----------------------------------------------------------------


def test_official_readiness_is_refused_before_m2(tmp_path):
    study = Study(tmp_path)
    study.session()
    with evaluate.opened(study.permit, book(study), SESSIONS, INSTANT, FREE, SYMBOLS) as opened:
        with pytest.raises(GateError, match="M2"):
            evaluate.run_evaluations(opened)
    lines, readiness, _ = run(study)
    assert readiness["label"] == "provisional counts, not readiness"
    assert readiness["official"] is False
    assert readiness["evaluated_through_session"] is None and readiness["trigger_session"] is None
    assert lines[0] == "== provisional counts, not readiness =="
    study.m2()
    lines, readiness, _ = run(study)
    assert readiness["official"] is True and lines[0] == "== official readiness counts =="


@pytest.mark.parametrize(
    "changes",
    [{"cat_per_share": "-1"}, {"cat_per_share": 0}, {"m0_sha256": "0" * 64}, {"extra": 1}],
)
def test_a_wrong_m2_is_an_error_not_an_absent_one(tmp_path, changes):
    study = Study(tmp_path)
    study.session()
    study.m2(**changes)
    with pytest.raises(GateError, match="M2"):
        run(study)


def test_m2_sets_the_cat_rate(tmp_path):
    study = Study(tmp_path)
    assert evaluate.load_m2(study.root, study.permit.m0) is None
    study.m2("0.000009")
    assert evaluate.load_m2(study.root, study.permit.m0) == Decimal("0.000009")


def test_a_mismatch_before_the_first_snapshot_makes_the_model_not_tested(tmp_path):
    study = Study(tmp_path)
    study.session()
    sent = et_ns(DAY, "09:00")
    study.add(
        "calls",
        study.call(DAY, None, JEV, None, None, kind="news", klass="mismatch", sent=sent),
    )
    ev = simulate(study)
    assert ev.not_tested[JEV] == "identity changed before the window"
    assert ev.result.positions(JEV, Z) == [] and ev.progress(1)[Z].not_tested


def test_a_logged_mismatch_freezes_the_model_for_the_rest_of_the_study(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    sent = et_ns(DAYS[0], "12:00")
    study.add(
        "calls",
        study.call(DAYS[0], None, JEV, None, None, kind="news", klass="mismatch", sent=sent),
    )
    study.session(DAYS[1])
    ev = simulate(study)
    assert ev.frozen_in(JEV) == 1 and ev.progress(2)[Z].trades == 1
    assert ev.progress(2)[Z].sample_days == 1  # the sample ends with the freeze session
    assert [p.case[0] for p in ev.result.positions(JEV, Z)] == [DAYS[0]]


# --- B4 and B1 ---------------------------------------------------------------------------


def synthetic_fit():
    rng = np.random.default_rng(7)
    rows = [
        {name: float(v) for name, v in zip(PLAN_FEATURES, rng.normal(size=8), strict=True)}
        | {"minutes_since_open": int(rng.integers(31, 390))}
        for _ in range(600)
    ]
    labels = [b4.LABELS[n % 3] for n in range(600)]
    fitted = b4.fit(
        b4.design(rows, ["AAPL"] * 600), labels, [n * 12 // 600 for n in range(600)], 12
    )
    return fitted, rows


def test_the_stored_b4_fit_scores_exactly_as_the_fit_did():
    fitted, rows = synthetic_fit()
    document = json.loads(json.dumps(fitted.document()))
    rebuilt = b4.frozen(document, b4.document_hash(document))
    symbols = ["AAPL"] * len(rows)
    assert rebuilt.score(rows, symbols).tolist() == fitted.score(rows, symbols).tolist()
    with pytest.raises(ValueError, match="hash"):
        b4.frozen(document | {"C": 10}, b4.document_hash(document))


def test_b4_trades_with_the_hash_checked_fit(tmp_path):
    fitted, _ = synthetic_fit()
    document = fitted.document()
    body = no_b4() | {
        "b4_no_news": {
            "C": fitted.c,
            "coefficients_sha256": b4.document_hash(document),
            "threshold": {"theta": 0.0, "comparator": ">"},
        }
    }
    study = Study(tmp_path, body)
    study.session(models=())
    with pytest.raises(GateError, match="B4"):
        simulate(study)  # no file
    path = study.root / "manifest" / "b4_no_news.json"
    path.write_text(json.dumps(document | {"intercept": [0, 0, 0]}))
    with pytest.raises(GateError, match="B4"):
        simulate(study)
    path.write_text(json.dumps(document))
    assert simulate(study).result.positions(JEV, "B4-no-news")


def test_b1_reproduces_the_plans_example():
    hold = Hold(et_ns(DAY, "10:01:01.500"), D("50.00"), et_ns(DAY, "15:55:00"), D("50.25"))
    trade = [(SYMBOL, 40, D("50.00"), 300 * SEC)]
    pnl, flagged = b1_daily(trade, {SYMBOL: hold}, DAY, FREE)
    assert (pnl, flagged) == (D("0.13"), ())
    assert b1_daily(trade, {SYMBOL: None}, DAY, FREE) == (D("0.00"), (SYMBOL,))


def test_b1_quotes_are_the_ones_in_force_or_the_next():
    def q(clock, bid="50.00", ask="50.02"):
        return Tick(et_ns(DAY, clock), SYMBOL, D(bid), D(ask))

    start, flat = et_ns(DAY, "10:01:01.500"), et_ns(DAY, "15:55:00")
    fresh = [q("10:01:00"), q("10:02:00"), q("15:54:58", "50.25", "50.27")]
    hold = b1_hold(fresh, start, flat)
    assert (hold.e0, hold.e1, hold.b1) == (fresh[0].t, fresh[2].t, D("50.25"))
    stale = [q("10:00:00"), q("10:02:00"), q("15:54:00"), q("15:55:07", "50.30", "50.32")]
    hold = b1_hold(stale, start, flat)
    assert (hold.e0, hold.e1, hold.b1) == (stale[1].t, stale[3].t, D("50.30"))
    assert b1_hold(stale[:3], start, flat) is None  # nothing at or after F
    assert b1_hold([], start, flat) is None


def test_b1_is_matched_to_the_strategys_trades(tmp_path):
    study = Study(tmp_path)
    study.session()
    ev = simulate(study)
    (value,) = evaluate.b1(study.permit, ev, JEV, Z, FREE).values()
    assert isinstance(value[0], Decimal) and value[1] == ()


# --- the founder's page ------------------------------------------------------------------


def row(page, strategy, model=JEV, variant="no_news"):
    (found,) = [
        r for r in page["rows"]
        if (r["strategy"], r["model"], r["variant"]) == (strategy, model, variant)
    ]  # fmt: skip
    return found


def test_the_provisional_values_of_a_hand_checked_trade(tmp_path):
    study = Study(tmp_path)
    study.session()
    _, _, path = run(study)
    page = provisional.read(path)
    got = row(page, "decision")
    # Fill 39 @ 50.02 on 50.00/50.02 (mid 50.01); stop at 49.94 on 49.94/49.96 (mid 49.95).
    notional = 39 * 50.02
    fees = 39 * 49.94 * 0.0000206 + 39 * 0.000195
    expected = {
        "gross_bps": 39 * (49.95 - 50.01) / notional * 1e4,
        "spread_bps": 39 * 0.02 / notional * 1e4,
        "fees_bps": fees / notional * 1e4,
        "model_bps": 0.000025 / notional * 1e4,  # its one no-news call
    }
    expected["net_bps"] = expected["gross_bps"] - sum(
        expected[n] for n in ("spread_bps", "fees_bps", "model_bps")
    )
    assert got["trades"] == 1
    for name, value in expected.items():
        assert math.isclose(got[name], value, rel_tol=1e-9), name
    b2 = row(page, "B2")
    assert b2["trades"] == 1 and b2["model_bps"] == 0.0 and b2["spread_bps"] > 0
    assert row(page, "B3", variant=None) == {
        "strategy": "B3", "model": JEV, "variant": None, "trades": 0,
        **dict.fromkeys(provisional.VALUES),
    }  # fmt: skip
    assert len(page["rows"]) == len(provisional.row_keys()) == 24


GOOD = {
    "strategy": "decision", "model": JEV, "variant": "news", "trades": 2,
    "gross_bps": 1.0, "spread_bps": 0.5, "fees_bps": 0.2, "model_bps": 0.1, "net_bps": 0.2,
}  # fmt: skip


@pytest.mark.parametrize(
    "document",
    [
        {"rows": [GOOD], "p_value": 0.01},
        {"rows": [GOOD], "generated_at": "2026-11-20"},
        {"rows": [GOOD | {"pnl": 1.0}]},
        {"rows": [GOOD | {"theta": 0.5}]},
        {"rows": [GOOD | {"daily": [1.0]}]},
        {"rows": [{k: v for k, v in GOOD.items() if k != "net_bps"}]},
        {"rows": [GOOD | {"net_bps": [1.0, 2.0]}]},
        {"rows": [GOOD | {"net_bps": "passed"}]},
        {"rows": [GOOD | {"net_bps": float("nan")}]},
        {"rows": [GOOD | {"net_bps": None}]},
        {"rows": [GOOD | {"trades": 0}]},
        {"rows": [GOOD | {"trades": 1.5}]},
        {"rows": [GOOD | {"strategy": "verdict"}]},
        {"rows": [GOOD | {"model": "other/model"}]},
        {"rows": [GOOD | {"variant": "q0.02"}]},
        {"rows": [GOOD, GOOD]},
        {"rows": GOOD},
        [GOOD],
    ],
)
def test_anything_outside_the_d0031_list_is_refused_everywhere(tmp_path, document):
    with pytest.raises(provisional.Refused):
        provisional.check(document)
    path = tmp_path / "provisional.json"
    with pytest.raises(provisional.Refused):
        provisional.encode(document)
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    assert provisional.read(path) is None


def test_the_file_is_the_one_fixed_path_and_owner_only(tmp_path, home):
    permit = Study(tmp_path / "data").permit
    path = home / ".config" / "trade-bot-5000" / "provisional.json"
    content = provisional.encode({"rows": [GOOD]})
    store.write_private(permit, content)
    store.write_private(permit, content)  # replaced atomically
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert provisional.read(path) == {"rows": [GOOD]}
    assert os.listdir(path.parent) == ["provisional.json"]
    with pytest.raises(TypeError):
        store.write_private(permit, path, content)  # no caller chooses a path
    path.chmod(0o644)
    assert provisional.read(path) is None


@pytest.mark.parametrize("where", ["home", "config", "folder"])
def test_a_path_inside_a_git_work_tree_is_refused(tmp_path, home, where):
    permit = Study(tmp_path).permit
    folder = home / ".config" / "trade-bot-5000"
    folder.mkdir(parents=True)
    top = {"home": home, "config": home / ".config", "folder": folder}[where]
    if where == "config":
        (top / ".git").write_text("gitdir: elsewhere")  # a linked work tree
    else:
        (top / ".git").mkdir()
    with pytest.raises(GateError, match="work tree"):
        store.write_private(permit, provisional.encode({"rows": []}))
    assert not (folder / "provisional.json").exists()


@pytest.mark.parametrize("target_exists", [False, True])
@pytest.mark.parametrize("link", ["file", "folder", "config"])
def test_a_symlink_anywhere_below_home_is_refused(tmp_path, home, link, target_exists):
    """The reviewer's case: a link in a checkout pointing outside it, and the reverse."""
    permit = Study(tmp_path / "data").permit
    checkout = tmp_path / "repo"
    (checkout / ".git").mkdir(parents=True)
    config = home / ".config"
    folder = config / "trade-bot-5000"
    path = {"file": folder / "provisional.json", "folder": folder, "config": config}[link]
    target = checkout / "target"
    if target_exists:
        target.write_text("kept") if link == "file" else target.mkdir()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    with pytest.raises(GateError, match="symbolic link"):
        store.write_private(permit, provisional.encode({"rows": []}))
    assert path.is_symlink()
    assert sorted(p.name for p in checkout.rglob("*")) == sorted(
        [".git"] + (["target"] if target_exists else [])
    )


@pytest.mark.parametrize(
    "raw",
    [
        '{"rows": [{"extra": true}], "rows": []}',
        '{"rows": [], "rows": []}',
        '{"rows": [%s]}' % (json.dumps(GOOD)[:-1] + ', "net_bps": 0.2}'),
    ],
)
def test_a_duplicate_key_refuses_the_whole_file(tmp_path, raw):
    path = tmp_path / "provisional.json"
    path.write_text(raw)
    path.chmod(0o600)
    assert provisional.read(path) is None


def test_the_default_file_is_in_the_config_directory_of_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert provisional.default_path() == tmp_path / ".config/trade-bot-5000/provisional.json"


def values_of(path):
    numbers = {r[n] for r in provisional.read(path)["rows"] for n in provisional.VALUES}
    return [v for v in numbers if v]


def test_no_value_reaches_output_logs_the_data_directory_or_the_repository(tmp_path, capfd, caplog):
    def tree():
        done = subprocess.run(
            ["git", "-C", str(REPO), "status", "--porcelain"], capture_output=True, text=True
        )
        return done.stdout

    caplog.set_level(logging.DEBUG)
    study = Study(tmp_path / "data")
    study.session(features={"10:15:00": {"ret_15m_bps": 20.0}})
    before = tree()
    lines, _, path = run(study)
    assert tree() == before
    captured = capfd.readouterr()
    values = values_of(path)
    assert len(values) >= 5
    texts = {"stdout": captured.out, "stderr": captured.err, "log": caplog.text}
    texts["report"] = "\n".join(lines)
    for file in study.root.rglob("*"):
        if file.is_file() and file.suffix in (".json", ".jsonl", ".txt", ".log"):
            texts[str(file)] = file.read_text()
    for where, text in texts.items():
        for value in values:
            assert repr(value)[:8] not in text, where
        for word in (*provisional.VALUES, "pnl", "-3.17"):
            assert word not in text, where
    assert captured.out == "" and path.is_file() and not path.is_relative_to(study.root)


def test_the_counts_do_not_depend_on_the_provisional_page(tmp_path, monkeypatch):
    study = Study(tmp_path)
    study.session()
    _, with_page, _ = run(study)

    def refuse(*args, **kwargs):
        raise RuntimeError("no page")

    monkeypatch.setattr(evaluate, "provisional_document", refuse)
    with pytest.raises(RuntimeError):
        run(study)
    assert json.loads((study.paths.shadow / "readiness.json").read_text()) == with_page


def test_running_twice_gives_the_same_outputs_and_leaves_the_log_alone(tmp_path):
    study = Study(tmp_path)
    study.session()
    before = (study.paths.log.read_bytes(), sorted(os.listdir(study.root / "manifest")))
    _, first, path = run(study)
    page = path.read_bytes()
    _, second, path = run(study)
    assert (first, page) == (second, path.read_bytes())
    assert (study.paths.log.read_bytes(), sorted(os.listdir(study.root / "manifest"))) == before


@pytest.mark.parametrize("error", [ValueError, ArithmeticError, AssertionError, KeyError])
def test_a_failure_prints_its_type_and_nothing_of_its_message(monkeypatch, capsys, error):
    def boom(*args, **kwargs):
        raise error("bid 50.02 pnl -3.17")

    class Source:
        def calendar(self, start, end):
            return CALENDAR

    monkeypatch.setattr(evaluate, "AlpacaData", Source)
    monkeypatch.setattr(evaluate, "evaluate", boom)
    monkeypatch.setattr(evaluate.os, "nice", lambda n: None)
    assert evaluate.main(["--data", "/nonexistent"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == f"failed: {error.__name__}\n"


def test_nothing_recorded_means_nothing_is_written(tmp_path):
    study = Study(tmp_path)
    lines = []
    assert evaluate.evaluate(study.root, CALENDAR, NOW, lines.append, SYMBOLS) == 0
    assert lines[0].startswith("nothing to evaluate") and not provisional.default_path().exists()
    assert "strategies" not in json.loads(checkpoint_path(study).read_text())


def test_without_m0_nothing_is_evaluated(tmp_path):
    with pytest.raises(GateError, match="M0"):
        evaluate.evaluate(tmp_path, CALENDAR, NOW, print, SYMBOLS)


# --- the ledger: S*, retries and exclusions (§1.7, §7.6) ---------------------------------


def two_ready_sessions(root, monkeypatch, ready=True):
    """With `ready`, minima scaled to one trade and one day: S* is session 1."""
    if ready:
        monkeypatch.setattr(sch, "MIN_TRADES", 1)
        monkeypatch.setattr(sch, "MIN_SAMPLE_DAYS", 1)
    study = Study(root)
    for day in DAYS[:2]:
        study.session(day, models=PINNED_MODELS)
    study.m2()
    return study


def unchanged(readiness):
    return {k: v for k, v in readiness.items() if k not in ("generated_at", "sha256", "ledger")}


def book(study):
    return ledger.load(study.permit)


def ledger_path(study):
    return study.paths.shadow / ledger.LEDGER


def checkpoint_path(study):
    return study.paths.shadow / ledger.CHECKPOINT


def test_a_mismatch_before_s_star_goes_down_the_retry_path_and_stays_excluded(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.m2()
    seal = afterclose.seal_path(study.paths, DAYS[0])
    good = seal.read_bytes()
    tamper(study, DAYS[0])
    previous = DAYS[0]
    for n, day in enumerate((DAYS + LATER)[1:6], 1):
        _, readiness, _ = run(study, now=after(previous))
        previous = day
        assert readiness["evaluated_through_session"] == 0, n  # still waited on
        assert book(study).sessions()[DAYS[0]]["status"] == status.PENDING
        study.session(day)  # the real after-close retries the earlier session
        if n == 2:
            seal.write_bytes(good)  # restored byte for byte: still distrusted
    _, readiness, _ = run(study, now=after(previous))
    record = json.loads(afterclose.summary_path(study.paths, DAYS[0]).read_text())
    state = book(study).sessions()[DAYS[0]]
    assert (state["status"], state["reason"]) == (status.EXCLUDED, status.MISMATCH), record
    assert readiness["sessions"][0]["status"] == sealed.MISMATCHED
    assert readiness["evaluated_through_session"] == 6
    assert trades(readiness)["sample_days"] == 5  # the other days, never day 1


def test_a_mismatch_before_s_star_cannot_let_a_later_session_trigger(tmp_path, monkeypatch):
    study = two_ready_sessions(tmp_path, monkeypatch)
    tamper(study, DAYS[0])
    _, readiness, _ = run(study)
    assert readiness["trigger_session"] is None and book(study).trigger is None


def test_a_mismatch_after_s_star_moves_nothing_and_fails_the_final_check(tmp_path, monkeypatch):
    study = two_ready_sessions(tmp_path, monkeypatch)
    _, first, _ = run(study)
    assert first["trigger_session"] == 1 and trades(first)["sample_days"] == 1
    fixed = ledger_path(study).read_bytes()
    selection = book(study).trigger
    assert [e["date"] for e in selection["sample"]] == [DAYS[0].isoformat()]
    evaluate.check_selected_seals(study.paths, selection)

    tamper(study, DAYS[0])
    lines, second, _ = run(study)
    assert unchanged(second) == unchanged(first) and "trigger session S*: 1" in lines
    assert ledger_path(study).read_bytes() == fixed
    with pytest.raises(sealed.IntegrityFailure):
        evaluate.check_selected_seals(study.paths, selection)
    assert selection["inputs"][0]["seal_sha256"] == selection["sample"][0]["completion_log_sha256"]
    with pytest.raises(GateError, match="after S"):
        book(study).append("m2", cat_per_share="0")


def files_of(study):
    return {
        "ledger": ledger_path(study),
        "checkpoint": checkpoint_path(study),
        "coverage": afterclose.summary_path(study.paths, DAYS[0]),
        "seal": afterclose.seal_path(study.paths, DAYS[0]),
        "m2": study.root / "manifest" / "M2.json",
        "m0": study.root / "manifest" / "M0.json",
        "log": study.paths.log,
        "quotes": study.unit(DAYS[0]).path(study.paths),
    }


def after(day):
    """Just after that day's close."""
    return datetime(day.year, day.month, day.day, 22, tzinfo=UTC)


def evaluated(root, monkeypatch, triggered, now=NOW):
    study = two_ready_sessions(root, monkeypatch, ready=triggered)
    _, readiness, _ = run(study, now=now)
    assert (readiness["trigger_session"] is not None) == triggered
    return study, readiness


def snapshot_of(study):
    return [
        p.read_bytes() if p.exists() else None
        for p in (ledger_path(study), checkpoint_path(study), provisional.default_path())
    ]


@pytest.mark.parametrize("triggered", [False, True])
@pytest.mark.parametrize(
    "name", ["ledger", "checkpoint", "coverage", "seal", "m2", "m0", "log", "quotes"]
)
def test_deleting_any_persisted_file_refuses(tmp_path, monkeypatch, name, triggered):
    study, _ = evaluated(tmp_path, monkeypatch, triggered)
    path = files_of(study)[name]
    path.chmod(0o600)
    path.unlink()
    before = snapshot_of(study)
    with pytest.raises(GateError):
        run(study)
    assert snapshot_of(study) == before
    with pytest.raises(GateError):  # and nothing can be started afresh
        evaluate.initialise(study.root)


def duplicate_key(raw: bytes) -> bytes:
    try:
        first = json.loads(raw)
    except ValueError:  # the ledger: one document per line
        first = json.loads(raw.split(b"\n")[0])
    key, value = next(iter(first.items()))
    return b"{" + f"{json.dumps(key)}: {json.dumps(value)}, ".encode() + raw[1:]


TAMPER = {
    "ledger": lambda raw: raw.replace(b'"sample_day"', b'"excluded"', 1),
    "checkpoint": lambda raw: raw.replace(b'"official": true', b'"official": false'),
    "m2": lambda raw: raw.replace(b'"cat_per_share": "0"', b'"cat_per_share": "1"'),
    "m0": lambda raw: raw.replace(b'"sip"', b'"iex"', 1),
}


@pytest.mark.parametrize("triggered", [False, True])
@pytest.mark.parametrize("damage", ["tamper", "duplicate", "garbage"])
@pytest.mark.parametrize("name", list(TAMPER))
def test_a_damaged_state_or_manifest_file_refuses(tmp_path, monkeypatch, name, damage, triggered):
    study, _ = evaluated(tmp_path, monkeypatch, triggered)
    path = files_of(study)[name]
    raw = path.read_bytes()
    changed = {"tamper": TAMPER[name], "duplicate": duplicate_key, "garbage": lambda r: b"[1]"}[
        damage
    ](raw)
    assert changed != raw
    path.chmod(0o600)
    path.write_bytes(changed)
    before = snapshot_of(study)
    with pytest.raises(GateError):
        run(study)
    assert snapshot_of(study) == before


@pytest.mark.parametrize("triggered", [False, True])
@pytest.mark.parametrize("damage", ["tamper", "duplicate", "garbage"])
@pytest.mark.parametrize("name", ["coverage", "seal"])
def test_a_damaged_session_file_is_handled_as_the_plan_says(
    tmp_path, monkeypatch, name, damage, triggered
):
    study, first = evaluated(tmp_path, monkeypatch, triggered, now=after(DAYS[1]))
    path = files_of(study)[name]
    raw = path.read_bytes()
    if damage == "tamper" and name == "coverage":
        changed = raw.replace(sha_of(study, DAYS[0]).encode(), b"0" * 64)
    else:
        changed = {
            "tamper": lambda r: r.replace(b'"r1",30,', b'"r1",31,', 1),
            "duplicate": duplicate_key,
            "garbage": lambda r: b"[1]",
        }[damage](raw)
    assert changed != raw
    path.write_bytes(changed)
    if not triggered and name == "coverage" and damage != "tamper":
        with pytest.raises(GateError, match=status.UNREADABLE):
            run(study, now=after(DAYS[1]))
        return
    _, second, _ = run(study, now=after(DAYS[1]))
    assert unchanged(second) == unchanged(first)  # completed evaluations stand
    state = book(study).sessions()[DAYS[0]]
    if triggered:
        assert not state["distrusted"]  # nothing is decided after S*
        with pytest.raises(sealed.IntegrityFailure):
            evaluate.check_selected_seals(study.paths, book(study).trigger)
    else:
        assert (state["status"], state["reason"], state["distrusted"]) == (
            status.EXCLUDED, status.MISMATCH, True
        )  # fmt: skip


@pytest.mark.parametrize(
    "damage",
    [
        lambda lines: lines[:-1],  # cut short
        lambda lines: lines[:1] + lines[2:],  # a gap
        lambda lines: lines + lines[-1:],
        lambda lines: [lines[0], lines[2], lines[1], *lines[3:]],
        lambda lines: [*lines[:-1], lines[-1][:-5]],
        lambda lines: [],
    ],
)
def test_a_ledger_that_does_not_match_its_chain_or_checkpoint_refuses(
    tmp_path, monkeypatch, damage
):
    study, _ = evaluated(tmp_path, monkeypatch, True)
    path = ledger_path(study)
    path.write_bytes(b"".join(damage(path.read_bytes().splitlines(keepends=True))))
    with pytest.raises(GateError, match="ledger"):
        run(study)


def test_nothing_is_evaluated_without_an_explicit_ledger(tmp_path):
    study = Study(tmp_path)
    study.session()
    ledger_path(study).unlink()
    checkpoint_path(study).unlink()
    with pytest.raises(GateError, match="missing"):
        run(study)
    assert not ledger_path(study).exists()
    evaluate.initialise(study.root)
    with pytest.raises(GateError, match="already exists"):
        evaluate.initialise(study.root)
    run(study)


# --- frozen inputs, final evaluations, complete inputs, --init ---------------------------


def test_each_input_is_read_once_and_a_change_between_reads_cannot_matter(tmp_path, monkeypatch):
    """The reviewer's interleaving: a second read of coverage would name the new seal."""
    study = Study(tmp_path)
    study.session()
    record = afterclose.summary_path(study.paths, DAY)
    seal = afterclose.seal_path(study.paths, DAY)
    original, fixed = record.read_bytes(), sha_of(study)
    seal.write_bytes(seal.read_bytes().replace(b'"r1",30,', b'"r1",31,', 1))
    other = original.replace(fixed.encode(), hashlib.sha256(seal.read_bytes()).hexdigest().encode())
    reads = {record: 0, seal: 0}
    real = Path.read_bytes

    def swapping(path):
        if path in reads:
            reads[path] += 1
            if path == record:
                return original if reads[path] == 1 else other
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", swapping)
    with pytest.raises(sealed.IntegrityFailure):
        sealed.check_final(study.paths, DAY, fixed)
    assert reads == {record: 1, seal: 1}
    reads.update({record: 0, seal: 0})
    found = sealed.evidence(study.paths, DAY)
    assert reads == {record: 1, seal: 1} and found.entries is None
    assert found.coverage_sha256 == hashlib.sha256(original).hexdigest()
    assert found.seal_file_sha256 == hashlib.sha256(real(seal)).hexdigest()


def test_a_later_mismatch_never_reopens_an_evaluation_already_run(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.m2()
    _, first, _ = run(study, now=after(DAYS[0]))
    assert first["evaluated_through_session"] == 1 and trades(first)["sample_days"] == 1
    (done,) = book(study).evaluations()
    tamper(study, DAYS[0])  # before S*, before any further close
    _, again, _ = run(study, now=after(DAYS[0]))
    assert unchanged(again) == unchanged(first) and book(study).evaluations() == [done]
    study.session(DAYS[1])
    _, second, _ = run(study, now=after(DAYS[1]))
    assert second["evaluated_through_session"] == 2  # the completed day is not waited on
    assert (trades(second)["trades"], trades(second)["sample_days"]) == (1, 1)  # day 2 only
    assert second["sessions"][0]["status"] == sealed.MISMATCHED
    assert book(study).evaluations()[0] == done


def rewrite(study, day, **changes):
    path = afterclose.summary_path(study.paths, day)
    store.write_json(study.permit, path, json.loads(path.read_text()) | changes)


def test_a_stored_sample_flag_the_files_contradict_refuses(tmp_path, monkeypatch):
    """The reviewer's case: execution coverage failed, then only `sample_day` flipped."""
    monkeypatch.setattr(sch, "MIN_TRADES", 1)
    monkeypatch.setattr(sch, "MIN_SAMPLE_DAYS", 1)
    study = Study(tmp_path)
    study.session(
        signals=("15:47:00",), quote=("49.95", "50.00"), quotes_until="15:47:00",
        ledger=[("15:47:10.000", "49.98", "50.00")], models=PINNED_MODELS,
    )  # fmt: skip
    study.m2()
    record = json.loads(afterclose.summary_path(study.paths, DAY).read_text())
    assert not record["execution_ok"] and not record["sample_day"]
    for changes in ({"sample_day": True}, {"sample_day": True, "execution_ok": True}):
        rewrite(study, DAY, **changes)
        with pytest.raises(GateError, match="contradict"):
            run(study)
        assert book(study).trigger is None and not book(study).evaluations()


@pytest.mark.parametrize(
    "changes", [{"support_ok": False}, {"download_complete": False}, {"seal_ok": False}]
)
def test_every_stored_flag_is_checked_against_the_recomputation(tmp_path, changes):
    study = Study(tmp_path)
    study.session()
    rewrite(study, DAY, **changes)
    with pytest.raises(GateError, match="contradict"):
        run(study)


def test_a_partial_record_is_not_a_written_form(tmp_path):
    study = Study(tmp_path)
    study.session()
    record = afterclose.summary_path(study.paths, DAY)
    record.write_text('{"resolved": true, "sample_day": true}')
    with pytest.raises(GateError, match=status.UNREADABLE):
        run(study)


def test_an_excluded_day_with_no_seal_hash_never_blocks_s_star(tmp_path, monkeypatch):
    monkeypatch.setattr(sch, "MIN_TRADES", 1)
    monkeypatch.setattr(sch, "MIN_SAMPLE_DAYS", 1)
    study = Study(tmp_path)
    study.session(DAYS[0], seal=False)
    path = afterclose.summary_path(study.paths, DAYS[0])
    store.write_json(study.permit, path, unsealable_record())
    study.session(DAYS[1], models=PINNED_MODELS)
    study.m2()
    _, readiness, _ = run(study)
    assert readiness["trigger_session"] == 2
    assert book(study).sessions()[DAYS[0]]["seal_sha256"] is None


@pytest.mark.parametrize("keep", ["seal and downloads", "seal", "downloads", "nothing"])
def test_lost_coverage_is_never_taken_for_pending(tmp_path, keep):
    """Never seen by an evaluation before: the files alone say after-close got that far."""
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.session(DAYS[1])
    afterclose.summary_path(study.paths, DAYS[0]).unlink()
    if "seal" not in keep:
        afterclose.seal_path(study.paths, DAYS[0]).unlink()
    if "downloads" not in keep:
        for feed in ("sip", "iex"):
            study.unit(DAYS[0], feed=feed).sidecar(study.paths).unlink()
    # even with nothing but its shadow-log rows, and however recent
    with pytest.raises(GateError, match=status.NO_COVERAGE):
        run(study, now=after(DAYS[1]))


@pytest.mark.parametrize(
    "kind,evaluations,sample,trigger",
    [
        (status.SAMPLE_DAY, 1, 1, 1),
        (status.EXCLUDED, 2, 1, 2),
        (status.UNSEALABLE, 2, 1, 2),
        (status.PENDING, 0, 0, None),
        (status.REFUSE, 0, 0, None),
    ],
)
def test_s_star_selection_follows_session_status_alone(
    tmp_path, monkeypatch, kind, evaluations, sample, trigger
):
    """Two perfect sessions; only what `session_status` says of day 1 changes."""
    study = two_ready_sessions(tmp_path, monkeypatch)
    real, calls = status.session_status, []

    def stub(inputs):
        calls.append(inputs)
        return status.Outcome(kind, "stub") if len(calls) == 1 else real(inputs)

    monkeypatch.setattr(status, "session_status", stub)
    if kind == status.REFUSE:
        with pytest.raises(GateError, match="stub"):
            run(study)
    else:
        _, readiness, _ = run(study)
        assert readiness["trigger_session"] == trigger
    assert len(book(study).evaluations()) == evaluations
    if trigger:
        assert len(book(study).trigger["sample"]) == sample


@pytest.mark.parametrize("name", ["seal", "log", "quotes"])
def test_an_expected_file_missing_on_the_first_run_refuses(tmp_path, name):
    study = Study(tmp_path)
    study.session()
    files_of(study)[name].unlink()
    with pytest.raises(GateError, match="refusing|missing"):
        run(study)
    assert not provisional.default_path().exists()


def friday(root):
    """The real study's shape at deployment: one session already sealed, no ledger."""
    study = Study(root, init=False)
    study.session(DAYS[0])
    return study


def test_init_lists_the_sessions_already_recorded_and_runs_only_once(tmp_path):
    study = friday(tmp_path)
    with pytest.raises(GateError, match="missing"):
        run(study)
    evaluate.initialise(study.root)
    (listed,) = book(study).entries[0]["sessions"]
    seal = afterclose.seal_path(study.paths, DAYS[0]).read_bytes()
    assert listed["date"] == DAYS[0].isoformat()
    assert listed["seal_sha256"] == hashlib.sha256(seal).hexdigest()
    made = ledger_path(study).read_bytes()
    for _ in range(2):
        with pytest.raises(GateError, match="already exists"):
            evaluate.initialise(study.root)
    assert ledger_path(study).read_bytes() == made
    _, readiness, _ = run(study)
    assert trades(readiness)["trades"] == 1


@pytest.mark.parametrize("name", ["seal", "coverage"])
def test_a_session_listed_at_init_is_expected_ever_after(tmp_path, name):
    study = friday(tmp_path)
    evaluate.initialise(study.root)
    files_of(study)[name].unlink()
    with pytest.raises(GateError, match="missing"):
        run(study)


def test_a_seal_changed_between_init_and_the_first_run_is_distrusted(tmp_path):
    study = friday(tmp_path)
    evaluate.initialise(study.root)
    tamper(study, DAYS[0])
    assert simulate(study).statuses[DAYS[0]].status == sealed.MISMATCHED


@pytest.mark.parametrize(
    "name",
    [
        ledger.LEDGER,
        ledger.CHECKPOINT,
        "readiness-selection.json",
        "readiness-exclusion-0001.json",
    ],
)
def test_init_refuses_while_any_evaluation_output_exists(tmp_path, name):
    study = friday(tmp_path)
    (study.paths.shadow / name).write_text("{}")
    with pytest.raises(GateError, match="already exists"):
        evaluate.initialise(study.root)


# --- unsealable, the prefix, evidence, catch-up (round 5) --------------------------------


def test_an_expected_day_with_no_evidence_waits_five_closes_then_needs_catching_up(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.session(DAYS[2])  # nothing at all of day 2
    study.m2()
    _, readiness, _ = run(study, now=after(DAYS[2]))
    assert readiness["evaluated_through_session"] == 1
    assert DAYS[1] not in book(study).sessions()
    with pytest.raises(GateError, match=status.NO_COVERAGE):
        run(study)  # five and more later closes


def test_quote_files_without_their_markers_are_evidence(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.session(DAYS[2])
    study.quotes(DAYS[1], [])  # day 2: quote files only, no log, no coverage
    for feed in ("sip", "iex"):
        study.unit(DAYS[1], feed=feed).sidecar(study.paths).unlink()
    study.unit(DAYS[1], kind="bars", feed="iex").sidecar(study.paths).unlink()
    study.m2()
    with pytest.raises(GateError, match=status.NO_COVERAGE):
        run(study, now=after(DAYS[2]))  # inside the window: still never pending
    assert [e["number"] for e in book(study).evaluations()] == [1]


@pytest.mark.parametrize("seal_gone", [False, True])
def test_a_terminal_unsealable_record_wins_over_a_leftover_seal_hash(
    tmp_path, monkeypatch, seal_gone
):
    monkeypatch.setattr(sch, "MIN_TRADES", 1)
    monkeypatch.setattr(sch, "MIN_SAMPLE_DAYS", 1)
    study = Study(tmp_path, init=False)
    study.session(DAYS[0])
    old = sha_of(study, DAYS[0])
    record = unsealable_record(DAYS[0]) | {"completion_log_sha256": old}
    store.write_json(study.permit, afterclose.summary_path(study.paths, DAYS[0]), record)
    if seal_gone:
        afterclose.seal_path(study.paths, DAYS[0]).unlink()
    evaluate.initialise(study.root)
    study.session(DAYS[1], models=PINNED_MODELS)
    study.m2()
    _, readiness, _ = run(study)
    assert readiness["trigger_session"] == 2
    assert [s["status"] for s in readiness["sessions"]] == [sealed.UNSEALABLE, sealed.SAMPLE]
    assert [e["date"] for e in book(study).trigger["sample"]] == [DAYS[1].isoformat()]
    run(study)  # and it stays so


@pytest.mark.parametrize("damage", ["coverage", "partial", "seal gone", "no coverage"])
def test_nothing_wrong_with_a_later_session_stops_an_earlier_s_star(tmp_path, monkeypatch, damage):
    study = two_ready_sessions(tmp_path, monkeypatch)
    path = afterclose.summary_path(study.paths, DAYS[1])
    if damage == "coverage":
        path.write_text("not json")
    elif damage == "partial":
        path.write_text('{"sample_day": true}')
    elif damage == "seal gone":
        afterclose.seal_path(study.paths, DAYS[1]).unlink()
    else:
        path.unlink()
    _, readiness, _ = run(study)
    assert readiness["trigger_session"] == 1 and DAYS[1] not in book(study).sessions()
    _, again, _ = run(study)
    assert unchanged(again) == unchanged(readiness)


def test_during_an_after_close_write_the_run_refuses_and_commits_nothing_of_that_day(tmp_path):
    study = Study(tmp_path)
    study.session(DAYS[0])
    study.m2()
    run(study, now=after(DAYS[0]))
    published = checkpoint_path(study).read_bytes()
    page = provisional.default_path().read_bytes()
    study.session(DAYS[1])
    record = afterclose.summary_path(study.paths, DAYS[1])
    finished = record.read_bytes()
    record.unlink()  # the seal is written, the coverage record not yet
    with pytest.raises(GateError, match=status.NO_COVERAGE):
        run(study, now=after(DAYS[1]))
    assert checkpoint_path(study).read_bytes() == published
    assert provisional.default_path().read_bytes() == page
    assert [e["number"] for e in book(study).evaluations()] == [1]
    assert DAYS[1] not in book(study).sessions()
    record.write_bytes(finished)  # and it goes on by itself
    _, readiness, _ = run(study, now=after(DAYS[1]))
    assert readiness["evaluated_through_session"] == 2


# --- tied receipts (step 1) --------------------------------------------------------------


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize("mismatch_seq", [0, 2])
def test_tied_receipts_are_processed_in_dispatch_order(tmp_path, order, mismatch_seq):
    """Three replies received at one instant, written to the log in any order and sent in
    the reverse of their sequence: the recorded sequence alone orders them."""
    study = Study(tmp_path)
    study.session(models=())
    i = index(DAY, "10:15:00")
    kappa = Session(DAY).kappa(i)
    received = kappa + 600 * MS
    price = {PINNED_MODELS[0]: None, PINNED_MODELS[1]: None}
    seqs = [s for s in range(3) if s != mismatch_seq]
    rows = [
        study.call(DAY, i, model, "no_news", 0.9, seq=seq, sent=kappa + (3 - seq) * MS,
                   received=received)
        for model, seq in zip(price, seqs, strict=True)
    ]  # fmt: skip
    rows.append(
        study.call(DAY, None, JEV, None, None, kind="news", klass="mismatch", seq=mismatch_seq,
                   sent=kappa + (3 - mismatch_seq) * MS, received=received)
    )  # fmt: skip
    for n in order:
        study.add("calls", rows[n])
    ev = simulate(study)
    assert ev.result.freezes == {JEV: received}
    recorded = {model for model, _ in ev.result.decisions.get((DAY, i, SYMBOL), {})}
    # JEV's price reply counts only if it was dispatched before its own mismatch.
    expected = {PINNED_MODELS[1]} | (set() if mismatch_seq == 0 else {JEV})
    assert recorded == expected


# --- validation never rests on assert ----------------------------------------------------


@pytest.mark.parametrize("flags", [[], ["-O"], ["-OO"]])
def test_an_unsealed_m2_is_refused_under_python_optimisation(tmp_path, flags):
    study = Study(tmp_path)
    path = study.root / "manifest" / "M2.json"
    code = (
        "import sys; from pathlib import Path\n"
        "from tradebot import evaluate; from tradebot.gate import load_m0, GateError\n"
        "root = Path(sys.argv[1])\n"
        "try:\n"
        "    evaluate.load_m2(root, load_m0(root))\n"
        "except GateError:\n"
        "    sys.exit(7)\n"
    )

    def check():
        command = [sys.executable, *flags, "-c", code, str(study.root)]
        return subprocess.run(command, capture_output=True).returncode

    good = {"m0_sha256": study.permit.m0.sha256, "cat_per_share": "0"}
    for document in (
        {"body": {"cat_per_share": "0"}},
        {"manifest": "M2", "sha256": "0" * 64, "body": good},
        {"manifest": "M0", "sha256": manifest_hash(good), "body": good},
    ):
        path.write_text(json.dumps(document))
        assert check() == 7, document
    path.write_text('{"body": 1, "body": 2}')
    assert check() == 7
    study.m2()
    assert check() == 0


def test_no_product_code_uses_assert():
    for path in (REPO / "src").rglob("*.py"):
        nodes = ast.walk(ast.parse(path.read_text()))
        assert not [n.lineno for n in nodes if isinstance(n, ast.Assert)], path.name
