"""Fail-closed classification, plan v1.1 step 1.1 / C3 sweeps, exact decimals and C8."""

import ast
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import requests
from plan_helpers import (
    JEV,
    NEXT_SESSION,
    SESSION,
    World,
    identity,
    ms,
    news_reply,
    outcome,
    price_reply,
)

from tradebot import shadow, store, stream
from tradebot.alpaca_data import (
    AlpacaData,
    decimal_field,
    next_scheduled_kappa,
    parse_calendar,
    parse_json,
)
from tradebot.clock import SteadyClock
from tradebot.decision import classify, eligible
from tradebot.download import Unit, download_unit
from tradebot.gate import authorize

US = timedelta(microseconds=1)
BAR = 60
I_M = identity(JEV)

# --- only a fully valid answer yields a score ------------------------------------------


def edit(body: bytes, change) -> bytes:
    data = json.loads(body)
    change(data)
    return json.dumps(data).encode()


def direction(data):
    return data["answers"]["direction_5m"]


NOT_A_SCORE = {
    "error_object": lambda d: d.update(error={"message": "refused"}),
    "error_string": lambda d: d.update(error="x"),
    "error_null": lambda d: d.update(error=None),
    "error_empty": lambda d: d.update(error={}),
    "errors_list": lambda d: d.update(errors=[]),
    "top_refusal": lambda d: d.update(refusal="no"),
    "answer_refusal_type": lambda d: direction(d).update(type="refusal"),
    "refusal_field": lambda d: direction(d).update(refusal=True),
    "error_field": lambda d: direction(d).update(error="x"),
    "unknown_field": lambda d: direction(d).update(note="x"),
    "bad_confidence": lambda d: direction(d).update(confidence=7),
    "unknown_type": lambda d: direction(d).update(type="score"),
    "no_type": lambda d: direction(d).pop("type"),
    "no_choice": lambda d: direction(d).pop("choice"),
    "no_probabilities": lambda d: direction(d).pop("probabilities"),
    "extra_option": lambda d: direction(d)["probabilities"].update(maybe=0.0),
    "string_probability": lambda d: direction(d)["probabilities"].update(up="0.6"),
    "nan_probability": lambda d: direction(d)["probabilities"].update(up=float("nan")),
    "inf_probability": lambda d: direction(d)["probabilities"].update(up=float("inf")),
    "answer_is_list": lambda d: d["answers"].update(direction_5m=[]),
    "answers_is_list": lambda d: d.update(answers=[]),
    "no_answers": lambda d: d.pop("answers"),
    "extra_question": lambda d: d["answers"].update(other={"type": "refusal"}),
    "wrong_question": lambda d: d.update(answers={"direction": direction(d)}),
    "other_identity": lambda d: d.update(provider="Else"),
    "no_provider": lambda d: d.pop("provider"),
}


@pytest.mark.parametrize("name", NOT_A_SCORE)
def test_nothing_but_a_clean_valid_answer_scores(tmp_path, name):
    body = edit(price_reply(), NOT_A_SCORE[name])
    result = classify("price", 200, body, I_M)
    assert result.answer is None
    world = World(tmp_path)
    world.market(BAR)
    job = world.snapshot(BAR)[0]
    world.runner.on_result(job, outcome(job, body))
    world.runner.finalize(BAR)
    assert all(r["score"] is None for r in world.rows("decisions", f"model = '{JEV}'"))
    assert world.rows("calls")[0]["outcome"] == "none"


@pytest.mark.parametrize("status", [None, 201, 204, 301, 400, 401, 402, 403, 429, 500, 529])
def test_no_other_status_scores(status):
    assert classify("price", status, price_reply(), I_M).answer is None


@pytest.mark.parametrize("name", ["error_null", "error_string", "top_refusal", "errors_list"])
def test_a_news_error_envelope_gives_no_judgment(name):
    body = edit(news_reply(), NOT_A_SCORE[name])
    assert classify("news", 200, body, I_M).answer is None


# --- step 1.1: eligibility and the cutoff, swept ---------------------------------------

KAPPA, SIGMA = SESSION.kappa(BAR), SESSION.sigma(BAR)


def us(instant: datetime) -> int:
    return round((instant - KAPPA) / US)


def oracle(e, r):
    """Plan step 1.1 in integer microseconds from kappa; sigma is kappa + 1 s."""
    return 0 <= e <= 100_000 and 0 < r <= 1_000_000 and e <= r and r - e <= 1_000_000


EDGES = [-1000, -1, 0, 1, 99_999, 100_000, 100_001, 999_999, 1_000_000, 1_000_001,
         1_099_999, 1_100_000, 1_100_001]  # fmt: skip


def test_eligibility_sweep():
    wrong = []
    for e in EDGES:
        for r in EDGES + [e - 1, e, e + 1, e + 999_999, e + 1_000_000, e + 1_000_001]:
            got, _ = eligible(KAPPA, SIGMA, KAPPA + e * US, KAPPA + r * US)
            if got != oracle(e, r):
                wrong.append((e, r, got))
            news, _ = eligible(None, None, KAPPA + e * US, KAPPA + r * US)
            assert news == (0 <= r - e <= 1_000_000)
    assert wrong == []
    for flags in ({"written": False}, {"dispatched": False}):
        assert not eligible(KAPPA, SIGMA, KAPPA, KAPPA + ms(5), **flags)[0]


def test_a_response_for_an_unwritten_or_undispatched_case_never_scores(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    job = world.snapshot(BAR)[0]
    for other in (job.__class__(**(job.__dict__ | {"seq": 999})),
                  job.__class__(**(job.__dict__ | {"i": BAR + 1}))):  # fmt: skip
        world.runner.on_result(other, outcome(other, price_reply()))
    reasons = [r["reason"] for r in world.rows("calls")]
    assert reasons == ["not_dispatched", "no_snapshot_record"]


@pytest.mark.parametrize("offset", [-1, 0, 1, 10_000])
@pytest.mark.parametrize("what", ["bar", "quote"])
def test_receipt_cutoff_sweep(tmp_path, what, offset):
    world = World(tmp_path)
    received = KAPPA + offset * US
    if what == "bar":
        for j in range(BAR):
            world.bar(j)
        world.quote(SESSION.tau(BAR) - ms(500))
        world.bar(BAR, received=received)
    else:
        for j in range(BAR + 1):
            world.bar(j)
        world.quote(SESSION.tau(BAR), received=received)
    world.snapshot(BAR)
    assert world.rows("snapshots")[0]["decidable"] == (offset <= 0)


def test_a_wall_clock_step_cannot_move_the_cutoff():
    wall = [datetime(2026, 12, 7, 15, 0, tzinfo=UTC)]
    mono = [0]
    clock = SteadyClock(lambda: wall[0], lambda: mono[0])
    start = clock.now()
    mono[0] += 10_000_000  # 10 ms of real time
    wall[0] = start - timedelta(milliseconds=10)  # the wall clock steps back
    assert clock.now() == start + ms(10)
    wall[0] = start + timedelta(hours=1)  # or forward
    assert clock.now() == start + ms(10)
    wall[0] = start - timedelta(seconds=5)
    assert clock.resync() < -timedelta(seconds=4)
    assert clock.now() >= start + ms(10)  # never backwards, even after taking it in
    previous = clock.now()
    for _ in range(3):
        mono[0] += 1_000_000
        assert clock.now() >= previous
        previous = clock.now()


# --- ordering, identity and C3 ---------------------------------------------------------


def mismatch(job):
    return price_reply(job.model, provider="Other")


@pytest.mark.parametrize("first_sent_gets", [0, 1, -1])
def test_replies_are_processed_by_receipt_then_dispatch(tmp_path, first_sent_gets):
    """The mismatch of the first dispatched call blocks a valid reply received at the same
    instant, whatever order they were published in; receipt time wins over dispatch."""
    world = World(tmp_path, symbols=("AAPL", "AMD"))
    world.market(BAR)
    jobs = [j for j in world.snapshot(BAR) if j.model == JEV]
    bad = outcome(jobs[0], mismatch(jobs[0]), latency=300)
    late = 300 - first_sent_gets
    good = outcome(jobs[1], price_reply(), latency=late)
    items = [
        (good.received_at, "result", "price", (jobs[1], good)),
        (bad.received_at, "result", "price", (jobs[0], bad)),
    ]
    shadow.process(world.runner, items)
    world.runner.finalize(BAR)
    (row,) = world.rows("decisions", f"model = '{JEV}' AND symbol = 'AMD' AND variant = 'no_news'")
    # received 1 ms before the mismatch: its decision stands; otherwise it is blocked
    assert (row["score"] is not None) == (first_sent_gets == 1)


def calendar():
    return parse_calendar(
        [
            {"date": "2026-12-07", "open": "09:30", "close": "16:00"},
            {"date": "2026-12-08", "open": "09:30", "close": "16:00"},
            {"date": "2026-12-24", "open": "09:30", "close": "13:00"},
            {"date": "2026-12-28", "open": "09:30", "close": "16:00"},
        ]
    )


@pytest.mark.parametrize("bar", [30, 31, 200, 377, 378])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_next_scheduled_kappa_sweep(bar, offset):
    got = next_scheduled_kappa(calendar(), SESSION.kappa(bar) + offset * US)
    if offset < 0:
        assert got == SESSION.kappa(bar)
    elif bar < 378:
        assert got == SESSION.kappa(bar + 1)
    else:
        assert got == NEXT_SESSION.kappa(30)


def test_after_a_half_session_the_next_kappa_is_the_next_sessions_first():
    half, after = calendar()[2], calendar()[3]
    assert next_scheduled_kappa(calendar(), half.kappa(198)) == after.kappa(30)
    assert next_scheduled_kappa(calendar(), half.kappa(198) - US) == half.kappa(198)
    assert next_scheduled_kappa(calendar(), after.kappa(378)) is None


def test_a_deferred_freeze_does_not_wait_for_the_bot(tmp_path):
    """Fixture 26: the response is late, then no snapshots are taken for minutes."""
    world = World(tmp_path)
    world.market(BAR)
    job = world.snapshot(BAR)[0]
    result = outcome(job, mismatch(job), sent=ms(50), latency=1000)
    world.runner.on_result(job, result)
    assert world.status.of(JEV) == "active"
    expected = SESSION.kappa(BAR + 1)
    assert world.status.of(JEV, expected - US) == "active"
    assert world.status.of(JEV, expected) == "frozen"
    world.market(BAR + 5)  # offline until here
    assert JEV not in {j.model for j in world.snapshot(BAR + 5)}
    assert world.status.state["models"][JEV]["phi"] == expected.isoformat()


def test_a_late_response_after_the_last_kappa_freezes_next_session(tmp_path):
    world = World(tmp_path)
    world.market(378)
    job = world.snapshot(378)[0]
    world.runner.on_result(job, outcome(job, mismatch(job), sent=ms(50), latency=1000))
    deferred = world.status.state["models"][JEV]["deferred_to"]
    assert datetime.fromisoformat(deferred) == NEXT_SESSION.kappa(30)


@pytest.mark.parametrize(
    "sent,latency,now",
    [(20, 300, True), (101, 300, False), (20, 981, False), (-10, 300, False), (-300, 300, False)],
)
def test_identity_effects_follow_eligibility(tmp_path, sent, latency, now):
    world = World(tmp_path)
    world.market(BAR)
    job = world.snapshot(BAR)[0]
    result = outcome(job, mismatch(job), sent=ms(sent), latency=latency)
    world.runner.on_result(job, result)
    entry = world.status.state["models"][JEV]
    if now:
        assert entry["phi"] == result.received_at.isoformat()
    else:
        assert entry["status"] == "active"
        assert datetime.fromisoformat(entry["deferred_to"]) > result.received_at


# --- C8 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("offset", [-1000, -1, 0, 1, 1000])
def test_a_record_counts_only_if_completed_before_sigma(tmp_path, offset):
    world = World(tmp_path)
    world.market(BAR)
    real = world.log.add

    def slow(table, *rows):
        real(table, *rows)
        if table == "snapshots":
            world.clock.set(SIGMA + offset * US)

    world.runner._log.add = slow
    jobs = world.snapshot(BAR)
    world.runner._log.add = real
    world.runner.finalize(BAR)
    if offset < 0:
        (row,) = world.rows("snapshots")
        assert row["written_at"] == (SIGMA + offset * US).astimezone(UTC).replace(tzinfo=None)
        assert jobs and world.rows("decisions")
    else:
        assert jobs == [] and world.rows("snapshots") == [] and world.rows("decisions") == []
        assert world.status.state["first_snapshot"] is None
        assert world.rows("events", "event = 'snapshot_missed'")


def test_a_frozen_models_queue_is_dropped_and_nothing_more_is_sent(tmp_path):
    world = World(tmp_path)
    world.connect_news()
    at = SESSION.tau(BAR) - timedelta(minutes=2)
    world.headline(at, article="1")
    world.headline(at, article="2")
    job, _ = world.runner.news_job(JEV, at)
    assert world.runner.may_send(job, at) is None
    world.status.first_snapshot(SESSION.kappa(30))
    world.runner.on_result(job, outcome(job, news_reply(provider="Other"), sent=timedelta(), at=at))
    assert world.runner._queues[JEV].pop(at) == (None, [])
    assert world.runner.news_job(JEV, at + ms(1)) == (None, [])
    assert world.runner.may_send(job, at + ms(1)) == "unsent_model_stopped"
    world.headline(at + ms(2), article="3")
    assert world.runner._queues[JEV].pop(at + ms(3)) == (None, [])
    assert world.rows("events", "event = 'news_pairs_dropped_for_model'")


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_a_pair_expires_at_the_send_instant(tmp_path, offset):
    world = World(tmp_path)
    world.connect_news()
    r = SESSION.tau(BAR)
    world.headline(r)
    job, _ = world.runner.news_job(JEV, r + timedelta(minutes=10) - US)  # taken in time
    at = r + timedelta(minutes=10) + offset * US
    assert world.runner.may_send(job, at) == (None if offset < 0 else "unsent_expired")


def test_a_price_call_is_sent_only_from_kappa_to_kappa_plus_100ms(tmp_path):
    world = World(tmp_path)
    world.market(BAR)
    job = world.snapshot(BAR)[0]
    for offset, ok in [(-1, False), (0, True), (100_000, True), (100_001, False)]:
        assert (world.runner.may_send(job, KAPPA + offset * US) is None) == ok


# --- C5: exact decimals, from the API's text to disk ------------------------------------

A, B_ = "100.123456789012345678", "100.123456789012345679"  # equal as float64
SIZE = "9007199254740993"  # 2**53 + 1


def test_historical_pages_keep_every_digit(tmp_path, monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "PKSYNTHETIC")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "synthetic-secret")
    raw = (
        f'{{"quotes":{{"AAPL":[{{"t":"2026-10-15T14:00:00Z","bp":{A},"ap":{B_},'
        f'"bs":{SIZE},"as":1}}]}},"next_page_token":null}}'
    )

    class Adapter(requests.adapters.BaseAdapter):
        def send(self, request, **kwargs):
            response = requests.Response()
            response.status_code, response._content = 200, raw.encode()
            response.request, response.url = request, request.url
            return response

        def close(self):
            pass

    source = AlpacaData(sleep=lambda s: None)  # the real alpaca-py client path
    source._data._session.mount("https://", Adapter())
    arm = authorize(tmp_path, smoke=False)
    unit = Unit("quotes", "iex", "AAPL", date(2026, 10, 15))
    assert download_unit(unit, source, arm) == 1
    stored = store.read_columns(unit.path(arm.paths), "bid, ask, bid_size, valid")
    assert stored == [(A, B_, SIZE, True)]
    assert Decimal(stored[0][0]) < Decimal(stored[0][1])


@pytest.mark.parametrize("bid,ask", [(A, B_), (B_, A), ("0.1", "0.1000000000000000000001")])
def test_live_frames_keep_every_digit_into_the_log_and_the_recording(tmp_path, bid, ask):
    world = World(tmp_path)
    for j in range(BAR + 1):
        world.bar(j)
    tau = SESSION.tau(BAR)
    stamp = tau.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    frame = f'[{{"T":"q","S":"AAPL","t":"{stamp}","bp":{bid},"ap":{ask},"bs":{SIZE},"as":1}}]'
    stream.feed(world.runner, "stocks", frame, tau + ms(10))
    bar = (
        f'[{{"T":"b","S":"AAPL","t":"2026-12-07T14:30:00Z","o":{A},"h":{B_},"l":{A},'
        f'"c":{B_},"v":{SIZE},"vw":{A}}}]'
    )
    stream.feed(world.runner, "stocks", bar, tau + ms(20))
    world.snapshot(BAR)
    world.recorder.flush()
    valid = Decimal(ask) >= Decimal(bid)
    folder = world.permit.paths.shadow / "recorded"
    (quote,) = [
        r
        for path in (folder / "quotes").glob("*.parquet")
        for r in store.read_columns(path, "bid, ask, bid_size, valid", f"bid_size = '{SIZE}'")
    ]
    assert quote == (bid, ask, SIZE, valid)
    bars = [
        r
        for path in (folder / "bars").glob("*.parquet")
        for r in store.read_columns(path, "high, close, volume", f"volume = '{SIZE}'")
    ]
    assert bars == [(B_, B_, SIZE)]
    row = world.rows("snapshots")[0]
    if valid and Decimal(ask) > Decimal(bid):
        assert (row["bid"], row["ask"]) == (bid, ask)


@pytest.mark.parametrize("text", ["NaN", "Infinity", "-Infinity", '"100.5"', "true", "null"])
def test_a_value_that_is_not_a_finite_decimal_is_not_used(tmp_path, text):
    world = World(tmp_path)
    frame = f'[{{"T":"q","S":"AAPL","t":"2026-12-07T15:00:00Z","bp":{text},"ap":2}}]'
    stream.feed(world.runner, "stocks", frame, SESSION.tau(BAR))
    assert not world.runner._quotes["AAPL"] and world.runner.counts["event:bad_message"] == 1


def test_floats_are_refused_not_converted(tmp_path):
    with pytest.raises(ValueError):
        decimal_field(1.5)
    assert parse_json("[1.10, 2]") == [Decimal("1.10"), Decimal(2)]
    arm = authorize(tmp_path, smoke=False)
    rows = [("AAPL", 0, 1.5, 1.5, 1.5, 1.5, 1.5, 1.5, 0)]
    with pytest.raises(TypeError):
        store.write_table(arm, arm.paths.market / "x.parquet", store.BARS, [rows])


def test_no_float_conversion_on_any_ingestion_or_storage_path():
    package = Path(shadow.__file__).parent
    for name in ("download", "store", "stream", "alpaca_data", "shadowlog"):
        tree = ast.parse((package / f"{name}.py").read_text())
        calls = [
            n.lineno
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "float"
        ]
        assert calls == [], name
