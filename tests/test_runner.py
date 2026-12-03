"""The shadow session: snapshot cutoff, dispatch, eligibility, identity, news, logging."""

import json
from datetime import timedelta

from plan_helpers import (
    JEV,
    SESSION,
    World,
    identity,
    ms,
    news_reply,
    outcome,
    pins,
    price_reply,
)

from tradebot.decision import PINNED_MODELS
from tradebot.runner import ModelStatus

BAR = 60  # an eligible bar, 10:30


def snapshot_row(world, symbol="AAPL"):
    return world.rows("snapshots", f"symbol = '{symbol}'")[-1]


def decision(world, model=JEV, variant="no_news", i=BAR):
    where = f"model = '{model}' AND variant = '{variant}' AND i = {i}"
    (row,) = world.rows("decisions", where)
    return row


def test_a_bar_counts_only_if_received_by_kappa(tmp_path):
    world = World(tmp_path)
    for j in range(BAR):
        world.bar(j)
    world.quote(SESSION.tau(BAR) - ms(1000))
    world.bar(BAR, received=SESSION.kappa(BAR) + timedelta(microseconds=1))
    assert world.snapshot(BAR) == []
    assert snapshot_row(world)["reasons"] == "no_bar_i"

    (tmp_path / "second").mkdir()
    world = World(tmp_path / "second", symbols=("MSFT",))
    for j in range(BAR):
        world.bar(j, "MSFT")
    world.quote(SESSION.tau(BAR) - ms(1000), symbol="MSFT")
    world.bar(BAR, "MSFT", received=SESSION.kappa(BAR))  # exactly at kappa (fixture 12)
    assert len(world.snapshot(BAR)) == 4
    assert snapshot_row(world, "MSFT")["decidable"]


def test_late_data_cannot_change_a_snapshot(tmp_path):
    """Fixture 14: a quote stamped <= tau but received after kappa is never used."""
    world = World(tmp_path)
    world.market(BAR)
    tau, kappa = SESSION.tau(BAR), SESSION.kappa(BAR)
    world.quote(tau, bid=50, ask=60, received=kappa + timedelta(microseconds=1))
    world.quote(tau + timedelta(microseconds=1), bid=70, ask=80, received=kappa)  # after tau
    world.bar(BAR + 1, close=999, received=kappa)  # a later bar index
    world.bar(10, close=999, received=kappa)  # a second copy of a bar is ignored
    world.snapshot(BAR)
    row = snapshot_row(world)
    assert (row["bid"], row["ask"]) == ("100.0", "100.02")
    (tmp_path / "clean").mkdir()
    clean = World(tmp_path / "clean")
    clean.market(BAR)
    clean.snapshot(BAR)
    assert snapshot_row(clean)["features"] == row["features"]


def test_the_latest_stamp_wins_even_if_received_earlier(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    tau = SESSION.tau(BAR)
    world.quote(tau - ms(100), bid=100.01, ask=100.03, received=tau - ms(50))
    world.quote(tau - ms(200), bid=90, ask=91, received=tau)
    world.snapshot(BAR)
    assert snapshot_row(world)["bid"] == "100.01"


def test_dispatch_order_variants_and_request_contents(tmp_path):
    world = World(tmp_path, symbols=("MSFT", "AAPL"))
    world.connect_news()
    world.headline(SESSION.tau(BAR) - timedelta(minutes=3), symbols=("MSFT",), text="SECRETWORD")
    assert world.judge(SESSION.tau(BAR) - timedelta(minutes=3)) is not None
    world.market(BAR)
    jobs = world.snapshot(BAR)
    order = [(j.model, j.symbol, j.variant) for j in jobs]
    expected = []
    for model in PINNED_MODELS:
        expected += [(model, "AAPL", "no_news"), (model, "MSFT", "no_news")]
        if model == JEV:  # only this model judged the headline: news bars are per model
            expected.append((model, "MSFT", "news"))
    assert order == expected
    assert [j.seq for j in jobs] == sorted(j.seq for j in jobs)
    for job in jobs:
        body = json.loads(job.body)
        assert body["provider"] == {"only": [job.tag], "allow_fallbacks": False}
        assert "SECRETWORD" not in job.body.decode()
        assert ("news" in body["state"]) == (job.variant == "news")
        assert (job.kappa, job.sigma) == (SESSION.kappa(BAR), SESSION.sigma(BAR))


def answer_all(world, jobs, **kwargs):
    for job in jobs:
        world.runner.on_result(job, outcome(job, price_reply(job.model), **kwargs))


def test_a_full_case_logs_every_model_and_variant(tmp_path):
    world = World(tmp_path)
    world.connect_news()
    world.market(BAR)
    jobs = world.snapshot(BAR)
    answer_all(world, jobs[:1])
    world.runner.on_result(jobs[1], outcome(jobs[1], failure="timeout"))
    world.runner.on_result(jobs[2], outcome(jobs[2], failure="unsent_late"))
    world.runner.on_result(jobs[3], outcome(jobs[3], price_reply(jobs[3].model), status=429))
    world.runner.finalize(BAR)
    assert snapshot_row(world)["support"]  # failures are model-local
    reasons = [decision(world, m)["reason"] for m in PINNED_MODELS]
    assert reasons == ["score", "timeout", "unsent_late", "http_429"]
    assert decision(world)["score"] == 0.6
    news = decision(world, variant="news")  # not a news bar: the no-news answer
    assert (news["score"], news["from_no_news"], news["news_bar"]) == (0.6, True, False)
    assert len(world.rows("decisions")) == 8
    call = world.rows("calls", f"model = '{JEV}'")[0]
    assert (call["served_model"], call["provider"]) == identity(JEV)
    assert call["eligible"] and call["outcome"] == "score" and len(call["request_hash"]) == 64


def test_late_and_unsent_answers_never_decide(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    a, b, c, d = world.snapshot(BAR)
    after_sigma = outcome(a, price_reply(a.model), sent=ms(90), latency=960)  # sigma + 50 ms
    sent_late = outcome(b, price_reply(b.model), sent=ms(101), latency=100)
    early = outcome(c, price_reply(c.model), sent=ms(-100), latency=500)
    for job, result in ((a, after_sigma), (b, sent_late), (c, early)):
        world.runner.on_result(job, result)
    world.runner.finalize(BAR)  # d never answered
    reasons = [decision(world, m)["reason"] for m in PINNED_MODELS]
    assert reasons == ["after_sigma", "sent_late", "sent_before_kappa", "no_answer"]
    assert all(r["score"] is None for r in world.rows("decisions"))
    classes = {r["class"] for r in world.rows("calls")}
    assert classes == {"match"}  # still classified, for identity telemetry


def test_an_eligible_identity_mismatch_freezes_at_receipt(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    jobs = world.snapshot(BAR)
    first = outcome(jobs[0], price_reply(jobs[0].model, provider="Other"), latency=200)
    world.runner.on_result(jobs[0], first)
    entry = world.status.state["models"][JEV]
    assert (entry["status"], entry["phi"]) == ("frozen", first.received_at.isoformat())
    world.runner.finalize(BAR)
    assert decision(world)["reason"] == "identity_mismatch"
    world.market(BAR + 1)
    assert JEV not in {j.model for j in world.snapshot(BAR + 1)}
    world.runner.finalize(BAR + 1)
    assert decision(world, i=BAR + 1)["reason"] == "model_frozen"
    assert world.rows("events", "event = 'model_frozen'")
    # the freeze is for the whole run: a restart keeps it
    again = ModelStatus(world.permit, world.permit.m0.sha256, world.permit.m0.models)
    assert again.of(JEV) == "frozen"


def test_an_ineligible_mismatch_defers_the_freeze_to_the_next_snapshot(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    jobs = world.snapshot(BAR)
    late = outcome(jobs[0], price_reply(jobs[0].model, served="other"), sent=ms(50), latency=1000)
    world.runner.on_result(jobs[0], late)  # received at sigma + 50 ms
    assert world.status.of(JEV) == "active"
    world.market(BAR + 1)
    assert JEV not in {j.model for j in world.snapshot(BAR + 1)}
    assert world.status.state["models"][JEV]["phi"] == SESSION.kappa(BAR + 1).isoformat()
    # a later eligible event cannot move Phi
    assert world.status.mismatch(JEV, SESSION.kappa(BAR + 2), True, None) is None


def test_an_earlier_eligible_freeze_discards_the_deferred_one(tmp_path):
    world = World(tmp_path)
    world.status.first_snapshot(SESSION.kappa(30))
    now = SESSION.kappa(BAR) + ms(1100)
    later = SESSION.kappa(BAR + 1)
    assert world.status.mismatch(JEV, now, False, later) == "freeze_deferred"
    assert world.status.mismatch(JEV, now + ms(10), True, later) == "frozen"
    assert world.status.settle(SESSION.kappa(BAR + 2)) == []
    assert world.status.state["models"][JEV]["phi"] == (now + ms(10)).isoformat()


def test_a_mismatch_before_the_first_snapshot_means_not_tested(tmp_path):
    world = World(tmp_path)
    world.connect_news()
    at = SESSION.news_connect + timedelta(minutes=1)
    world.headline(at)
    world.judge(at, body=news_reply(provider="Other"))
    assert world.status.of(JEV) == "not_tested"
    assert world.rows("judgments") == []
    world.market(BAR)
    assert JEV not in {j.model for j in world.snapshot(BAR)}


def test_a_failed_news_judgment_is_never_neutral(tmp_path):
    world = World(tmp_path)
    world.connect_news()
    at = SESSION.tau(BAR) - timedelta(minutes=5)
    refusal = news_reply().replace(b'"type": "noul"', b'"type": "refusal"')
    failures = [
        {"body": refusal},
        {"body": news_reply(), "status": 500},
        {"failure": "timeout"},
        {"body": news_reply(), "latency": 1001},  # never usable
        {"body": b"garbage"},
    ]
    for n, failure in enumerate(failures):
        world.headline(at, article=str(n))
        assert world.judge(at, **failure) is not None
    assert world.rows("judgments") == []
    world.market(BAR)
    jobs = world.snapshot(BAR)
    assert [j.variant for j in jobs if j.model == JEV] == ["no_news"]  # not a news bar
    assert len(world.rows("calls", "kind = 'news' AND outcome = 'none'")) == 5


def test_a_news_judgment_is_usable_from_its_response_and_drives_the_with_news_call(tmp_path):
    world = World(tmp_path)
    world.connect_news()
    world.market(BAR)
    tau = SESSION.tau(BAR)
    world.headline(tau - ms(100))
    world.judge(tau - ms(100), body=news_reply(noul=0.5, tone="negative"), latency=900)
    assert [j.variant for j in world.snapshot(BAR) if j.model == JEV] == ["no_news"]  # u >= tau
    world.market(BAR + 1)
    jobs = [j for j in world.snapshot(BAR + 1) if j.model == JEV]
    assert [j.variant for j in jobs] == ["no_news", "news"]
    news = json.loads(jobs[1].body)["state"]["news"]
    assert (news["news_material_neg_15m"], news["news_minutes_since_material"]) == (1, 0)
    world.runner.on_result(jobs[0], outcome(jobs[0], price_reply(up=0.2)))
    world.runner.on_result(jobs[1], outcome(jobs[1], price_reply(up=0.9)))
    world.runner.finalize(BAR + 1)
    assert decision(world, i=BAR + 1)["score"] == 0.2
    assert decision(world, variant="news", i=BAR + 1)["score"] == 0.9


def test_news_coverage_decides_support(tmp_path):
    """Fixture 13: a disconnect inside the 60-minute lookback."""
    world = World(tmp_path)
    world.market(BAR)
    world.connect_news()
    world.runner.on_news_connection(False, SESSION.tau(BAR) - timedelta(minutes=10))
    world.runner.on_news_connection(True, SESSION.tau(BAR) - timedelta(minutes=9))
    assert world.snapshot(BAR)  # still dispatched
    row = snapshot_row(world)
    assert row["decidable"] and row["news_covered"] is False and row["support"] is False


def test_news_while_disconnected_is_ignored_and_the_queue_is_cleared_at_the_close(tmp_path):
    world = World(tmp_path)
    world.headline(SESSION.news_connect + ms(1))  # before the acknowledgement
    assert world.runner.news_job(JEV, SESSION.news_connect + ms(2)) == (None, [])
    world.connect_news()
    world.headline(SESSION.close - timedelta(minutes=1), article="2")
    world.runner.close()
    assert world.runner.news_job(JEV, SESSION.close - timedelta(seconds=1)) == (None, [])
    assert world.rows("events", "event = 'news_queue_cleared'")


def test_no_news_entitlement_drops_the_condition_and_news_calls(tmp_path):
    world = World(tmp_path, news=False)
    world.market(BAR)
    jobs = world.snapshot(BAR)
    assert {j.variant for j in jobs} == {"no_news"}
    assert snapshot_row(world)["support"]
    world.runner.finalize(BAR)
    assert decision(world, variant="news")["reason"] == "no_news_entitlement"


def test_a_snapshot_after_sigma_is_an_outage_not_a_record(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    assert world.snapshot(BAR, late=ms(1000)) == []
    assert world.rows("snapshots") == []
    world.runner.finalize(BAR)
    assert world.rows("decisions") == []


def test_a_not_tested_model_is_never_called(tmp_path):
    world = World(tmp_path, model_pins=pins(**{JEV: "no endpoint"}))
    world.market(BAR)
    assert JEV not in {j.model for j in world.snapshot(BAR)}
    world.runner.finalize(BAR)
    assert decision(world)["reason"] == "model_not_tested"
