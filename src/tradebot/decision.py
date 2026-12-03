"""Fail-closed client for OpenRouter's Decisions API (D-0004, D-0006, D-0008).

Request and response shapes follow, as read on 2026-12-02:
  https://openrouter.ai/docs/guides/features/decisions
  https://openrouter.ai/docs/guides/features/decisions-schema

The API is alpha. Our assumptions about it are `served_model_matches`, the `_parse_*`
functions and `_read_envelope` below (marked ASSUMPTION); change them only here.

Nothing here raises to the caller. Reasons are fixed codes: no response body, exception
message or exception class name is kept, and served metadata is stored only if it is
plainly safe, so the API key cannot travel into logs.

A reply that contradicts itself (repeated JSON keys, an `error` beside answers, extra
fields in an answer, a choice that disagrees with its probabilities) is no decision.
"""

import http.client
import json
import logging
import math
import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from tradebot.clock import Clock, elapsed_ms
from tradebot.news import Judgment
from tradebot.question import (
    DIRECTION_KEY,
    DIRECTIONS,
    NEWS_QUESTIONS,
    PRICE_QUESTIONS,
    TONES,
)

HOST = "openrouter.ai"
PATH = "/api/alpha/decisions"
KEY_ENV = "OPENROUTER_API_KEY"
TIMEOUT_MS = 1000  # D-0003
MAX_BODY = 65_536

PINNED_MODELS = (  # D-0004, D-0021, in panel order; changing the panel is a founder decision
    "typesafe/jev-1.14",
    "cloudflare/clef-flash",
    "liquid/d1.2",
    "perplexity/pplx-decider-v1.2",
)

log = logging.getLogger(__name__)

# What a served model or provider name may look like. Anything else is not stored.
_SAFE_NAME = re.compile(r"[A-Za-z0-9 ._:/()+&~-]{1,100}")
_UNSAFE = "[unsafe]"
_KEY_FRAGMENT = 8  # a name sharing this many consecutive characters with the key is unsafe

# Class names are chosen by whoever raises, so only these exact types are ever named.
_NAMED_ERRORS = {
    cls: cls.__name__
    for cls in (
        ArithmeticError,
        AssertionError,
        AttributeError,
        IndexError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        UnicodeEncodeError,
        ValueError,
        ZeroDivisionError,
    )
}


def error_class(error: BaseException) -> str:
    """A loggable name for an exception, from a fixed list."""
    return _NAMED_ERRORS.get(type(error), "Other")


class Transport(Protocol):
    def post(self, headers: dict[str, str], body: bytes, timeout_s: float) -> tuple[int, bytes]:
        """POST to the Decisions endpoint and return (status, body)."""


class HttpTransport:
    """The real transport. http.client follows no redirects, so the key goes to one host only."""

    def post(self, headers: dict[str, str], body: bytes, timeout_s: float) -> tuple[int, bytes]:
        connection = http.client.HTTPSConnection(HOST, timeout=timeout_s)
        try:
            connection.request("POST", PATH, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(MAX_BODY + 1)
        finally:
            connection.close()


@dataclass(frozen=True)
class Reply:
    """Outcome of one call. `reason` is None only for a fully valid, expected answer."""

    model: str
    reason: str | None
    latency_ms: float
    served_model: str | None = None
    provider: str | None = None
    cost: float | None = None
    alert: bool = False


@dataclass(frozen=True)
class PriceReply(Reply):
    choice: str | None = None
    probabilities: dict[str, float] | None = None


@dataclass(frozen=True)
class NewsReply(Reply):
    judgment: Judgment | None = None


class DecisionClient(Protocol):
    model: str

    def decide(self, state: dict) -> PriceReply: ...

    def judge_news(self, state: dict) -> NewsReply: ...


class _Unusable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def served_model_matches(pinned: str, served: str) -> bool:
    """ASSUMPTION: the served ID is the pinned ID, optionally with a -YYYYMMDD snapshot
    before any ":variant" (the docs show both "typesafe/jev-1.14" and
    "typesafe/jev-1.14-20261014"). Anything else counts as another model.
    """
    base, colon, variant = pinned.partition(":")
    dated = re.escape(base) + r"-[0-9]{8}" + re.escape(colon + variant)
    return served == pinned or re.fullmatch(dated, served) is not None


def _unit(value) -> float:
    """A finite number in [0, 1]."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _Unusable("malformed_answer")
    if not 0 <= value <= 1:  # also rejects NaN
        raise _Unusable("malformed_answer")
    return float(value)


def _unique_keys(pairs: list) -> dict:
    """json.loads silently keeps the last of two equal keys; that hides a contradiction."""
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _Unusable("contradictory_body")
    return out


# ASSUMPTION: the documented fields of each answer type. Any other field is not understood.
_ANSWER_FIELDS = {
    "choice": {"type", "choice", "probabilities", "confidence"},
    "noul": {"type", "noul", "confidence"},
}


def _typed(answer, kind: str) -> dict:
    if not isinstance(answer, dict):
        raise _Unusable("malformed_answer")
    if answer.get("type") == "refusal":
        raise _Unusable("refusal")
    if answer.get("type") != kind:
        raise _Unusable("unexpected_answer_type")
    if not set(answer) <= _ANSWER_FIELDS[kind]:
        raise _Unusable("contradictory_answer")
    if "confidence" in answer:
        _unit(answer["confidence"])
    return answer


def _safe_name(value, key: str) -> str | None:
    """The value unchanged, None if absent, or _UNSAFE. Never shortened or rewritten:
    two different providers must never look the same.
    """
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _SAFE_NAME.fullmatch(value) or key in value:
        return _UNSAFE
    fragments = range(len(key) - _KEY_FRAGMENT + 1)
    if any(key[i : i + _KEY_FRAGMENT] in value for i in fragments):
        return _UNSAFE
    return value


def _parse_choice(answer, options: tuple[str, ...]) -> tuple[str, dict[str, float]]:
    """ASSUMPTION: `probabilities` (optional in the schema) lists exactly our options, sums
    to 1 within rounding, and `choice` is its largest entry. Otherwise we do not use it.
    """
    answer = _typed(answer, "choice")
    choice = answer.get("choice")
    if choice not in options:
        raise _Unusable("unknown_choice")
    raw = answer.get("probabilities")
    if not isinstance(raw, dict) or set(raw) != set(options):
        raise _Unusable("bad_probabilities")
    probabilities = {k: _unit(raw[k]) for k in options}
    if abs(sum(probabilities.values()) - 1) > 0.02:
        raise _Unusable("bad_probabilities")
    if probabilities[choice] < max(probabilities.values()):
        raise _Unusable("bad_probabilities")
    return choice, probabilities


def _parse_price(answers: dict) -> dict:
    choice, probabilities = _parse_choice(answers[DIRECTION_KEY], DIRECTIONS)
    return {"choice": choice, "probabilities": probabilities}


def _parse_news(answers: dict) -> dict:
    material = _unit(_typed(answers["material"], "noul").get("noul"))
    tone, _ = _parse_choice(answers["tone"], TONES)
    return {"judgment": Judgment(material, tone)}


class OpenRouterClient:
    """One pinned model, no fallback.

    The first served (model, provider) seen, or the `baseline` passed in, is expected from
    then on. Any other value raises an alert and blocks the model for the life of this
    client (D-0004: back to shadow mode).
    """

    def __init__(
        self,
        model: str,
        transport: Transport,
        clock: Clock,
        key_provider: Callable[[], str | None] = lambda: os.environ.get(KEY_ENV),
        timeout_ms: float = TIMEOUT_MS,
        baseline: tuple[str, str] | None = None,
    ):
        if model not in PINNED_MODELS:
            raise ValueError("model is not one of the pinned panel IDs (D-0004)")
        if not 0 < timeout_ms <= TIMEOUT_MS:
            raise ValueError(f"timeout_ms must be in (0, {TIMEOUT_MS}] (D-0003)")
        self.model = model
        self._transport = transport
        self._clock = clock
        self._key_provider = key_provider
        self._timeout_ms = timeout_ms
        self._baseline = baseline
        self._blocked = False

    def decide(self, state: dict) -> PriceReply:
        return self._ask(PriceReply, state, PRICE_QUESTIONS, _parse_price)

    def judge_news(self, state: dict) -> NewsReply:
        return self._ask(NewsReply, state, NEWS_QUESTIONS, _parse_news)

    def _ask(self, reply_type, state: dict, questions: dict, parse: Callable):
        started = self._clock.monotonic_ns()
        seen: dict = {}
        answer: dict = {}
        reason = None
        try:
            key = (self._key_provider() or "").strip()  # read at call time, never kept
            if not key:
                raise _Unusable("missing_api_key")
            body = self._call(key, state, questions, started)
            answers = self._read_envelope(body, key, seen)
            if set(answers) != set(questions):
                raise _Unusable("missing_or_unexpected_answer")
            answer = parse(answers)
        except _Unusable as failure:
            reason = failure.reason
        except Exception as error:  # fail closed on anything; message and class are dropped
            reason = f"client_error:{error_class(error)}"
        latency = elapsed_ms(started, self._clock.monotonic_ns())
        return reply_type(self.model, reason, latency, **seen, **answer)

    def _call(self, key: str, state: dict, questions: dict, started: int) -> bytes:
        payload = json.dumps(
            {
                "model": self.model,
                "state": state,
                "questions": questions,
                "provider": {"allow_fallbacks": False},
            },
            allow_nan=False,
        ).encode()
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        timeout_s = self._timeout_ms / 1000
        result: dict = {}
        done = threading.Event()

        def run() -> None:
            try:
                result["response"] = self._transport.post(headers, payload, timeout_s)
            except BaseException as error:  # never let the thread print a traceback
                result["error"] = error
            finally:
                done.set()

        # A socket timeout is per read; waiting on the thread bounds the whole call.
        threading.Thread(target=run, daemon=True).start()
        finished = done.wait(timeout_s)
        if not finished or elapsed_ms(started, self._clock.monotonic_ns()) > self._timeout_ms:
            raise _Unusable("timeout")
        error = result.get("error")
        if error is not None:
            if isinstance(error, TimeoutError):
                raise _Unusable("timeout")
            if isinstance(error, OSError | http.client.HTTPException):
                raise _Unusable("connection_error")
            raise _Unusable(f"client_error:{error_class(error)}")
        status, body = result["response"]
        if not 200 <= status < 300:  # includes 402 and 403 (D-0008)
            raise _Unusable(f"http_{int(status)}")
        return body

    def _read_envelope(self, body: bytes, key: str, seen: dict) -> dict:
        """Record served model, provider and cost into `seen`, then check them."""
        if len(body) > MAX_BODY:
            raise _Unusable("malformed_body")
        try:
            data = json.loads(body, object_pairs_hook=_unique_keys)
        except (ValueError, RecursionError):
            raise _Unusable("malformed_body") from None
        if not isinstance(data, dict):
            raise _Unusable("malformed_body")

        served = _safe_name(data.get("model"), key)
        provider = _safe_name(data.get("provider"), key)
        seen["served_model"], seen["provider"] = served, provider
        usage = data.get("usage")
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if isinstance(cost, int | float) and not isinstance(cost, bool) and math.isfinite(cost):
            seen["cost"] = float(cost)

        # ASSUMPTION: `provider` is optional in the schema, but D-0004 needs it to detect a
        # change, so an answer without it is not used.
        if served is None or provider is None:
            if self._baseline is not None:  # it was there before: that is a change
                self._alert(seen, "served model or provider disappeared", served, provider)
            raise _Unusable("missing_served_model_or_provider")
        if _UNSAFE in (served, provider):
            self._alert(seen, "unsafe served model or provider", served, provider)
            raise _Unusable("unsafe_served_metadata")
        if not served_model_matches(self.model, served):
            self._alert(seen, "unexpected served model", served, provider)
            raise _Unusable("unexpected_served_model")
        if self._baseline is None and not self._blocked:
            self._baseline = (served, provider)
        if self._blocked or (served, provider) != self._baseline:
            self._alert(seen, "served model or provider changed", served, provider)
            raise _Unusable("served_model_changed")
        if "error" in data:  # an error beside answers is not an unambiguous success
            raise _Unusable("contradictory_body")
        answers = data.get("answers")
        if not isinstance(answers, dict):
            raise _Unusable("malformed_body")
        return answers

    def _alert(self, seen: dict, what: str, served: str | None, provider: str | None) -> None:
        seen["alert"] = True
        self._blocked = True
        log.warning("%s for %s: served=%r provider=%r", what, self.model, served, provider)
