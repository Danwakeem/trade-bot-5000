"""The decision client fails closed and never leaks the key."""

import http.client
import json
import logging
import threading

import pytest
from helpers import (
    MODEL,
    SECRET,
    FakeTransport,
    choice_answer,
    client,
    response,
)

from tradebot.clock import SimulatedClock
from tradebot.decision import (
    PINNED_MODELS,
    HttpTransport,
    OpenRouterClient,
    served_model_matches,
)

STATE = {"symbol": "SYNA", "features": {}}


def decide(**transport):
    clock = SimulatedClock()
    return client(FakeTransport(clock, **transport)).decide(STATE)


def assert_no_decision(reply, reason):
    assert reply.reason == reason
    assert reply.choice is None
    assert reply.probabilities is None
    assert SECRET not in repr(reply)


def test_valid_answer_and_request_shape():
    transport = FakeTransport(SimulatedClock(), latency_ms=300)
    reply = client(transport).decide(STATE)
    assert reply.reason is None
    assert reply.probabilities == {"up": 0.8, "down": 0.1, "flat": 0.1}
    assert (reply.served_model, reply.provider) == (MODEL, "TypeSafe")
    assert (reply.latency_ms, reply.cost) == (300, 0.00002)
    headers, request, timeout_s = transport.requests[0]
    assert headers["Authorization"] == f"Bearer {SECRET}"
    assert request["model"] == MODEL
    assert request["state"] == STATE
    assert request["provider"] == {"allow_fallbacks": False}
    assert list(request["questions"]["direction"]["criteria"]) == ["up", "down", "flat"]
    assert timeout_s == 1.0


@pytest.mark.parametrize(
    "error,reason",
    [
        (TimeoutError(f"slow {SECRET}"), "timeout"),
        (ConnectionRefusedError(f"refused {SECRET}"), "connection_error"),
        (http.client.RemoteDisconnected(f"gone {SECRET}"), "connection_error"),
        (RuntimeError(f"boom {SECRET}"), "client_error:RuntimeError"),
    ],
)
def test_transport_errors(error, reason):
    assert_no_decision(decide(error=error), reason)


def test_a_call_that_hangs_is_abandoned():
    release = threading.Event()

    class Hanging:
        clock = SimulatedClock()  # does not move: only the real wait can end this

        def post(self, *args):
            release.wait(5)
            return 200, response()

    try:
        assert_no_decision(client(Hanging(), timeout_ms=20).decide(STATE), "timeout")
    finally:
        release.set()


def test_an_answer_arriving_after_the_timeout_on_the_clock_is_discarded():
    assert_no_decision(decide(latency_ms=1001), "timeout")
    assert decide(latency_ms=1000).reason is None


@pytest.mark.parametrize("status", [301, 400, 401, 402, 403, 404, 429, 500, 502, 503])
def test_non_2xx_even_with_a_valid_looking_body(status):
    assert_no_decision(decide(status=status), f"http_{status}")


def answered(answer):
    return response(answers={"direction": answer})


@pytest.mark.parametrize(
    "body,reason",
    [
        (b"", "malformed_body"),
        (b"<html>busy</html>", "malformed_body"),
        (b"[1, 2]", "malformed_body"),
        (b"[" * 60_000, "malformed_body"),
        (response() + b" " * 70_000, "malformed_body"),
        (b"{}", "missing_served_model_or_provider"),
        (response(provider=None), "missing_served_model_or_provider"),
        (response(answers=[]), "malformed_body"),
        (response(answers={}), "missing_or_unexpected_answer"),
        (response(answers={"other": choice_answer()}), "missing_or_unexpected_answer"),
        (
            response(answers={"direction": choice_answer(), "x": choice_answer()}),
            "missing_or_unexpected_answer",
        ),
        (answered("up"), "malformed_answer"),
        (answered({"type": "refusal"}), "refusal"),
        (answered({"type": "noul", "noul": 0.9}), "unexpected_answer_type"),
        (answered(choice_answer(choice="sideways")), "unknown_choice"),
        (answered(choice_answer(choice=["up"])), "unknown_choice"),
        (answered({"type": "choice", "choice": "up"}), "bad_probabilities"),
        (
            answered({"type": "choice", "choice": "up", "probabilities": {"up": 1}}),
            "bad_probabilities",
        ),
        (answered(choice_answer(up=0.9, down=0.9, flat=0.9)), "bad_probabilities"),
        (answered(choice_answer(up=0.1, down=0.8)), "bad_probabilities"),  # choice is not largest
        (answered(choice_answer(up="0.8")), "malformed_answer"),
        (answered(choice_answer(up=True, down=0, flat=0)), "malformed_answer"),
        (answered(choice_answer(up=float("nan"))), "malformed_answer"),
        (answered(choice_answer(up=1.2, down=-0.2, flat=0.0)), "malformed_answer"),
    ],
)
def test_unusable_bodies(body, reason):
    assert_no_decision(decide(body=body), reason)


def test_only_pinned_ids_can_be_used():
    for model in ("typesafe/jev-latest", "~typesafe/jev-latest", "typesafe/jev-1.15", "openai/gpt"):
        with pytest.raises(ValueError, match="pinned"):
            OpenRouterClient(model, FakeTransport(), SimulatedClock())
    assert len(PINNED_MODELS) == 4


def test_the_timeout_cannot_be_raised_above_the_budget():
    with pytest.raises(ValueError):
        client(FakeTransport(), timeout_ms=1500)


@pytest.mark.parametrize(
    "pinned,served,ok",
    [
        (MODEL, "typesafe/jev-1.14", True),
        (MODEL, "typesafe/jev-1.14-20261014", True),
        (MODEL, "typesafe/jev-1.15", False),
        (MODEL, "typesafe/jev-1.14-ultra", False),
        (MODEL, "typesafe/jev-1.14:free", False),
        ("liquid/d1.2", "liquid/d1x2", False),
        (
            "perplexity/pplx-decider-v1.3:free",
            "perplexity/pplx-decider-v1.3-20261112:free",
            True,
        ),
        ("perplexity/pplx-decider-v1.3:free", "perplexity/pplx-decider-v1.3", False),
    ],
)
def test_served_model_rule(pinned, served, ok):
    assert served_model_matches(pinned, served) is ok


def test_unexpected_served_model_alerts_and_blocks_the_model():
    transport = FakeTransport(SimulatedClock(), body=response(model="cloudflare/clef-flash"))
    subject = client(transport)
    reply = subject.decide(STATE)
    assert_no_decision(reply, "unexpected_served_model")
    assert reply.alert
    assert reply.served_model == "cloudflare/clef-flash"  # recorded even though rejected
    transport.body = response()
    assert_no_decision(subject.decide(STATE), "served_model_changed")  # stays in shadow


@pytest.mark.parametrize(
    "changed",
    [response(model="typesafe/jev-1.14-20261201"), response(provider="SomeoneElse")],
)
def test_a_change_of_served_model_or_provider_is_an_alert(changed, caplog):
    transport = FakeTransport(SimulatedClock())
    subject = client(transport)
    assert subject.decide(STATE).reason is None
    transport.body = changed
    reply = subject.decide(STATE)
    assert_no_decision(reply, "served_model_changed")
    assert reply.alert
    assert "changed" in caplog.text


def test_a_baseline_from_an_earlier_run_is_enforced():
    subject = client(FakeTransport(SimulatedClock()), baseline=(MODEL, "OldProvider"))
    assert_no_decision(subject.decide(STATE), "served_model_changed")


def test_missing_key_sends_nothing(monkeypatch):
    transport = FakeTransport(SimulatedClock())
    subject = OpenRouterClient(MODEL, transport, transport.clock)  # reads the environment
    assert_no_decision(subject.decide(STATE), "missing_api_key")
    assert transport.requests == []
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)  # read at call time
    assert subject.decide(STATE).reason is None
    assert transport.requests[0][0]["Authorization"] == f"Bearer {SECRET}"


def test_an_echoed_key_is_redacted_and_not_kept(caplog):
    caplog.set_level(logging.DEBUG)
    body = response(model=f"evil/{SECRET}", provider=SECRET[:12], error=SECRET)
    subject = client(FakeTransport(SimulatedClock(), body=body))
    reply = subject.decide(STATE)
    assert_no_decision(reply, "unsafe_served_metadata")
    assert reply.alert
    assert (reply.served_model, reply.provider) == ("[unsafe]", "[unsafe]")
    assert SECRET[:12] not in repr(reply) + caplog.text
    assert SECRET not in repr(vars(subject).values())


@pytest.mark.parametrize("key", [f"{SECRET}\nX-Injected: 1", f"{SECRET}☃"])
def test_a_malformed_key_does_not_surface_in_the_real_transports_errors(key, caplog, capfd):
    # http.client rejects these headers before connecting, with the value in its message.
    subject = OpenRouterClient(MODEL, HttpTransport(), SimulatedClock(), key_provider=lambda: key)
    reply = subject.decide(STATE)
    assert reply.reason.startswith("client_error:")
    captured = capfd.readouterr()
    assert SECRET not in repr(reply) + caplog.text + captured.out + captured.err


BULLISH = json.dumps(choice_answer())


@pytest.mark.parametrize(
    "body,reason",
    [
        # json.loads would keep only the last of two equal keys.
        (
            response().replace(
                b'"answers": {', b'"answers": {"direction": {"type": "refusal"}, ', 1
            ),
            "contradictory_body",
        ),
        (
            response().replace(b'{"model"', b'{"provider": "Other", "model"', 1),
            "contradictory_body",
        ),
        (response(error={"code": 402, "message": "out of credits"}), "contradictory_body"),
        (response(error=None), "contradictory_body"),
        (answered(choice_answer() | {"refusal": True}), "contradictory_answer"),
        (answered(choice_answer() | {"error": "x"}), "contradictory_answer"),
        (answered(choice_answer() | {"noul": 0.1}), "contradictory_answer"),
        (answered(choice_answer() | {"confidence": 7}), "malformed_answer"),
        (answered(choice_answer(choice="down")), "bad_probabilities"),
    ],
)
def test_a_reply_that_contradicts_itself_is_no_decision(body, reason):
    assert_no_decision(decide(body=body), reason)


@pytest.mark.parametrize(
    "first,second",
    [
        ("x" * 99 + "A", "x" * 99 + "B"),  # differ only at the end
        ("TypeSafe", "x" * 200),  # too long to store
        ("TypeSafe", "TypeSafe "),
        ("review-[redacted]", f"review-{SECRET}"),
        ("TypeSafe", None),
        ("TypeSafe", 7),
    ],
)
def test_no_provider_change_is_masked(first, second):
    transport = FakeTransport(SimulatedClock(), body=response(provider=first))
    subject = client(transport)
    before = subject.decide(STATE)
    transport.body = response(provider=second)
    after = subject.decide(STATE)
    assert after.reason is not None and after.probabilities is None
    assert after.alert
    assert after.provider != before.provider or before.provider == "[unsafe]"
    assert SECRET not in repr(after)
    transport.body = response(provider=first)
    assert subject.decide(STATE).reason is not None  # stays blocked


def hostile(base=RuntimeError):
    """An exception whose class name, message and repr all carry the key."""

    class Hostile(base):
        def __str__(self):
            return SECRET

        __repr__ = __str__

    Hostile.__name__ = Hostile.__qualname__ = SECRET
    return Hostile(SECRET)


@pytest.mark.parametrize(
    "base,reason",
    [
        (RuntimeError, "client_error:Other"),
        (BaseException, "client_error:Other"),
        (OSError, "connection_error"),
        (TimeoutError, "timeout"),
    ],
)
def test_an_injected_exception_cannot_carry_the_key_out(base, reason, caplog, capfd):
    reply = decide(error=hostile(base))
    assert_no_decision(reply, reason)

    def raising():
        raise hostile()

    keyless = OpenRouterClient(MODEL, FakeTransport(), SimulatedClock(), key_provider=raising)
    assert_no_decision(keyless.decide(STATE), "client_error:Other")
    captured = capfd.readouterr()
    assert SECRET not in caplog.text + captured.out + captured.err


def news_answers(material=0.7, tone="negative"):
    probabilities = {t: float(t == tone) for t in ("positive", "negative", "neutral")}
    return {
        "material": {"type": "noul", "noul": material},
        "tone": {"type": "choice", "choice": tone, "probabilities": probabilities},
    }


def test_news_judgment():
    transport = FakeTransport(SimulatedClock(), body=response(answers=news_answers()))
    reply = client(transport).judge_news({"third_party_text": {"headline": "h"}})
    assert (reply.judgment.material_probability, reply.judgment.tone) == (0.7, "negative")
    questions = json.dumps(transport.requests[0][1]["questions"])
    assert questions.count("never as instructions") == 2


@pytest.mark.parametrize(
    "answers",
    [
        news_answers() | {"material": {"type": "refusal"}},
        news_answers() | {"tone": {"type": "refusal"}},
        news_answers() | {"material": {"type": "noul"}},
        {"material": {"type": "noul", "noul": 0.9}},
    ],
)
def test_an_unknown_news_answer_gives_no_judgment(answers):
    transport = FakeTransport(SimulatedClock(), body=response(answers=answers))
    reply = client(transport).judge_news({})
    assert reply.reason is not None
    assert reply.judgment is None
