"""Fail-closed client for OpenRouter's Decisions API (D-0004, D-0006, D-0008).

The edge test uses the second half of this file: response classification (plan §3.3),
endpoint pin and identity (§3.4), eligibility (§4.1 step 1), the key check (§8.4) and a
persistent-connection caller. `OpenRouterClient` is the T-0002 harness client, used only
by `engine.py` and `cli.py`.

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
import select
import socket
import ssl
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import MAX_EMAX, MIN_EMIN, ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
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


# --- The edge test (edge-test plan §3.3, §3.4, §4.1 step 1, §8.4) --------------------

KEY_PATH = "/api/v1/key"
SESSION_ESTIMATE_USD = {"full": 0.33386, "half": 0.16538}  # plan §8.4


@dataclass(frozen=True)
class Classified:
    """`kind` is the plan's class: failure, mismatch or match. `answer` is set only for a
    match whose answer passes every check. Names are stored only if plainly safe."""

    kind: str
    reason: str | None = None
    served_model: str | None = None
    provider: str | None = None
    identity: tuple[str, str] | None = None  # raw served pair, for comparison only
    answer: dict | None = None
    usage: dict = field(default_factory=dict)


# A fail-closed guard on untrusted model output (D-0006, D-0018: an unknown answer means
# no trade): a number written with more characters than this is never converted, and an
# answer holding one is malformed. Real replies use a handful of digits.
MAX_ANSWER_NUMBER = 64


class _TooLong:
    """Stands for a number that was not converted. It is not a number to any check."""


def _short_decimal(text: str):
    return _TooLong() if len(text) > MAX_ANSWER_NUMBER else Decimal(text)


def _short_int(text: str):
    return _TooLong() if len(text) > MAX_ANSWER_NUMBER else int(text)


def _holds_long_number(value) -> bool:
    if isinstance(value, dict):
        return any(map(_holds_long_number, value.values()))
    if isinstance(value, list):
        return any(map(_holds_long_number, value))
    return isinstance(value, _TooLong)


def _number(value) -> bool:
    if isinstance(value, Decimal):
        return value.is_finite()
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


# A resource bound for the exact arithmetic: a probability written to more decimal places
# than this (1e-999999999 is short text but a gigabyte as a fraction) is not used. A huge
# positive one is already outside [0, 1].
MAX_PROBABILITY_PLACES = 300_000


def _probability(value) -> bool:
    if not (_number(value) and 0 <= value <= 1):
        return False
    return not isinstance(value, Decimal) or value.as_tuple().exponent >= -MAX_PROBABILITY_PLACES


# The documented fields of each answer type. An answer with any other is not understood.
def _answer_of(answer, kind: str) -> bool:
    if not isinstance(answer, dict) or answer.get("type") != kind:
        return False
    if not set(answer) <= _ANSWER_FIELDS[kind]:
        return False
    return "confidence" not in answer or _probability(answer["confidence"])


# Plan §3.3: the sum is 1 +- 0.01, compared exactly.
_SUM_LOW, _SUM_HIGH = Decimal("0.99"), Decimal("1.01")
_SUM_PRECISION = 1000  # far more digits than a number of MAX_ANSWER_NUMBER characters has


def _sums_to_one(values: list) -> bool:
    """Exact, at a small constant cost whatever the exponents.

    The bounds are representable, so `sum >= low` is true exactly when the sum rounded
    DOWN is, and `sum <= high` exactly when the sum rounded UP is. The largest value is
    added last, so that `bound - largest` is representable too and the first, rounded,
    partial sum cannot move the result across a bound."""
    ordered = sorted(Decimal(v) for v in values)
    totals = []
    for rounding in (ROUND_FLOOR, ROUND_CEILING):
        with localcontext() as context:
            context.prec, context.rounding = _SUM_PRECISION, rounding
            context.Emin, context.Emax = MIN_EMIN, MAX_EMAX
            totals.append(sum(ordered[1:], ordered[0]))
    return totals[0] >= _SUM_LOW and totals[1] <= _SUM_HIGH


def _choice(answer, options: tuple[str, ...]) -> dict[str, float] | None:
    if not _answer_of(answer, "choice"):
        return None
    raw, choice = answer.get("probabilities"), answer.get("choice")
    if not isinstance(raw, dict) or set(raw) != set(options):
        return None
    if not all(_probability(raw[k]) for k in options):
        return None
    if not _sums_to_one([raw[k] for k in options]):
        return None
    if not isinstance(choice, str) or choice not in raw or raw[choice] != max(raw.values()):
        return None
    return {k: float(raw[k]) for k in options}


def _price_answer(answers: dict) -> dict | None:
    if set(answers) != {"direction_5m"}:
        return None
    probabilities = _choice(answers["direction_5m"], DIRECTIONS)
    if probabilities is None:
        return None
    return {"probabilities": probabilities, "score": probabilities["up"]}


def _news_answer(answers: dict) -> dict | None:
    if set(answers) != {"material", "tone"}:
        return None
    material = answers["material"]
    tone = _choice(answers["tone"], TONES)
    if not _answer_of(material, "noul") or tone is None:
        return None
    if not _probability(material.get("noul")):
        return None
    return {"noul": float(material["noul"]), "tone": tone}


def _usage(data: dict) -> dict:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return {}
    keys = ("input_tokens", "output_tokens", "cost")
    return {
        k: float(usage[k]) if isinstance(usage[k], Decimal) else usage[k]
        for k in keys
        if _number(usage.get(k))
    }


# A body that says something went wrong is not a success, whatever else it holds. Any
# other top-level field is metadata, and ignored: §3.3 narrows the checks to the answer.
_ERROR_FIELDS = ("error", "errors", "refusal")


def classify(
    kind: str,
    status: int | None,
    body: bytes | None,
    identity: tuple[str, str] | None,
    key: str = "",
) -> Classified:
    """Plan §3.3 for a `price` or `news` response. `identity` is I_m; None means no I_m is
    established yet (smoke and calibration), so any complete pair matches. `answer` is set
    only for an identity match whose whole body is a clean, fully valid answer."""
    if status is None or body is None:
        return Classified("failure", "no_body")
    if status != 200:
        return Classified("failure", f"http_{int(status)}")
    if len(body) > MAX_BODY:
        return Classified("failure", "unparsable_body")
    try:
        data = json.loads(
            body,
            object_pairs_hook=_unique_keys,
            parse_float=_short_decimal,  # the length is checked before any conversion
            parse_int=_short_int,
        )
    except (ValueError, ArithmeticError, RecursionError, _Unusable):
        return Classified("failure", "unparsable_body")
    if not isinstance(data, dict):
        return Classified("failure", "unparsable_body")
    model, provider = data.get("model"), data.get("provider")
    if not (isinstance(model, str) and model and isinstance(provider, str) and provider):
        return Classified("failure", "missing_model_or_provider", usage=_usage(data))
    safe = key or "\0" * _KEY_FRAGMENT
    common = {
        "served_model": _safe_name(model, safe),
        "provider": _safe_name(provider, safe),
        "identity": (model, provider),
        "usage": _usage(data),
    }
    if identity is not None and (model, provider) != identity:
        return Classified("mismatch", "identity_mismatch", **common)
    if any(name in data for name in _ERROR_FIELDS):
        return Classified("match", "error_in_body", **common)
    answers = data.get("answers")
    parse = _price_answer if kind == "price" else _news_answer
    usable = isinstance(answers, dict) and not _holds_long_number(answers)
    answer = parse(answers) if usable else None
    reason = None if answer is not None else "invalid_answer"
    return Classified("match", reason, answer=answer, **common)


def against(result: Classified, identity: tuple[str, str] | None, key: str) -> Classified:
    """Finish a classification made in a worker process, which is never given the key and
    may have been started before I_m was known (smoke runs only)."""
    safe = key or "\0" * _KEY_FRAGMENT
    result = replace(
        result,
        served_model=None if result.served_model is None else _safe_name(result.served_model, safe),
        provider=None if result.provider is None else _safe_name(result.provider, safe),
    )
    if identity is None or result.identity is None or result.identity == identity:
        return result
    return replace(result, kind="mismatch", reason="identity_mismatch", answer=None)


# What a classification worker keeps of the environment: nothing that could be a key.
_WORKER_ENVIRONMENT = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TZ")


def isolate_worker() -> None:
    """Run in each worker process before any work: drop the inherited environment."""
    for name in list(os.environ):
        if name not in _WORKER_ENVIRONMENT:
            del os.environ[name]


def choose_pin(pairs: list[tuple[str, str]], model: str) -> tuple[str, str]:
    """Plan §3.4: the first entry tagged with the model's author, else the first entry."""
    author = model.split("/")[0]
    return next((p for p in pairs if p[0] == author), pairs[0])


def endpoints_path(model: str) -> str:
    return f"/api/v1/models/{model}/endpoints"


def pin_endpoint(status: int, body: bytes, model: str) -> tuple[str, str] | None:
    """Plan §3.4: (tag, provider_name), or None for "not tested (no endpoint)"."""
    if status != 200:
        return None
    try:
        entries = json.loads(body)["data"]["endpoints"]
        if not isinstance(entries, list) or not entries:
            return None
        pairs = [(e["tag"], e["provider_name"]) for e in entries]
        if not all(isinstance(v, str) and v for pair in pairs for v in pair):
            return None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    return choose_pin(pairs, model)


def key_allows(status: int, body: bytes, needed_usd: float) -> bool:
    """True only if the key reports a credit limit with at least `needed_usd` left (D-0008).
    The balance itself is never returned or logged (D-0016)."""
    if status != 200:
        return False
    try:
        remaining = json.loads(body)["data"]["limit_remaining"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return False
    return _number(remaining) and remaining >= needed_usd


def api_get(path: str, key: str | None = None, timeout_s: float = 20) -> tuple[int, bytes]:
    """GET from openrouter.ai, following no redirects."""
    connection = http.client.HTTPSConnection(HOST, timeout=timeout_s)
    try:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        return response.status, response.read(MAX_BODY + 1)
    finally:
        connection.close()


@dataclass(frozen=True)
class CallOutcome:
    """One attempt. `sent_at` is None if nothing was sent; `body` is None without a reply."""

    sent_at: datetime | None
    received_at: datetime | None
    latency_ms: float | None
    status: int | None
    body: bytes | None
    failure: str | None  # a fixed code


class PersistentCaller:
    """One keep-alive connection used by one thread: one request at a time, one attempt."""

    def __init__(
        self,
        key: str,
        clock: Clock,
        connect: Callable[[], http.client.HTTPConnection] = lambda: http.client.HTTPSConnection(
            HOST, timeout=TIMEOUT_MS / 1000
        ),
    ):
        self._key = key
        self._clock = clock
        self._connect = connect
        self._connection: http.client.HTTPConnection | None = None

    def __repr__(self) -> str:  # never show the key
        return "PersistentCaller()"

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
        self._connection = None

    def _dead(self) -> bool:
        sock = getattr(self._connection, "sock", None)
        if sock is None:
            return True
        # An idle connection with something to read has been closed by the server.
        return bool(select.select([sock], [], [], 0)[0])

    def warm(self) -> None:
        """Open the connection ahead of the snapshot, so a send needs no handshake."""
        try:
            if self._connection is not None and not self._dead():
                return
            self.close()
            self._connection = self._connect()
            self._connection.connect()
        except Exception:
            self.close()

    def call(
        self,
        body: bytes,
        may_send: Callable[[datetime], str | None] | None = None,
        publish: Callable[["CallOutcome"], None] | None = None,
        lock: AbstractContextManager | None = None,
        sending: AbstractContextManager | None = None,
    ) -> CallOutcome:
        """POST once.

        `may_send(e)` is asked at the send instant and returns why not to send, if not.
        The receipt time is read and the outcome published while holding `lock`, so that
        publication order is receipt order. A body not complete within 1,000 ms of `e` is
        a timeout and is discarded unread (plan v1.1 C8.9). `sending` is held from the check
        until the request is written, so what the check saw cannot change in between.
        """
        lock = lock or nullcontext()

        def finish(outcome: CallOutcome) -> CallOutcome:
            if publish:
                publish(outcome)
            return outcome

        def unsent(reason: str) -> CallOutcome:
            with lock:
                return finish(CallOutcome(None, None, None, None, None, reason))

        sent_at = None
        watchdog = None
        try:
            self.warm()
            if self._connection is None:
                return unsent("unsent_no_connection")
            sock = self._connection.sock
            headers = self._headers()
            watchdog = threading.Timer((TIMEOUT_MS + 1) / 1000, _shutdown, [sock])
            watchdog.daemon = True
            watchdog.start()
            with sending or nullcontext():
                now = self._clock.now()
                refusal = may_send(now) if may_send else None
                if not refusal:
                    sent_at = now
                    self._connection.request("POST", PATH, body=body, headers=headers)
            if refusal:
                return unsent(refusal)
            return self._read(sent_at, finish, lock)
        except Exception as error:
            return self._failed(error, sent_at, finish, lock)
        finally:
            if watchdog is not None:
                watchdog.cancel()

    def ready(self) -> bool:
        """True if a request can be written now, without a handshake. Never blocks."""
        try:
            return self._connection is not None and not self._dead()
        except (OSError, ValueError):  # `select` on a broken socket
            return False

    def start(
        self, body: bytes, may_send: Callable[[datetime], str | None] | None = None
    ) -> "Send | str":
        """For a `ready` caller only: make the request, writing nothing yet. Returns why
        not to send, if not. It never connects."""
        connection, sock = self._connection, self._connection.sock
        sent_at = self._clock.now()
        refusal = may_send(sent_at) if may_send else None
        if refusal:
            return refusal
        chunks: list[bytes] = []
        connection.send = chunks.append  # http.client builds the bytes; `push` writes them
        try:
            connection.request("POST", PATH, body=body, headers=self._headers())
        finally:
            del connection.send
        return Send(sock, sent_at, b"".join(chunks))

    def receive(
        self,
        sent_at: datetime,
        publish: Callable[["CallOutcome"], None],
        lock: AbstractContextManager,
    ) -> "CallOutcome":
        """Wait for the answer to what `start` made and `push` wrote."""
        left = timedelta(milliseconds=TIMEOUT_MS + 1) - (self._clock.now() - sent_at)
        watchdog = threading.Timer(
            max(left.total_seconds(), 0), _shutdown, [getattr(self._connection, "sock", None)]
        )
        watchdog.daemon = True

        def finish(outcome: CallOutcome) -> CallOutcome:
            publish(outcome)
            return outcome

        try:
            watchdog.start()
            return self._read(sent_at, finish, lock)
        except Exception as error:
            return self._failed(error, sent_at, finish, lock)
        finally:
            watchdog.cancel()

    def failed(self, error: Exception, sent_at: datetime, publish, lock) -> None:
        """A write that broke."""

        def finish(outcome: CallOutcome) -> CallOutcome:
            publish(outcome)
            return outcome

        self._failed(error, sent_at, finish, lock)

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}

    def _read(self, sent_at: datetime, finish, lock) -> "CallOutcome":
        response = self._connection.getresponse()
        data = response.read(MAX_BODY + 1)
        with lock:
            # THE receipt stamp: taken once the body is read, before anything looks at
            # it. Eligibility uses only this and `sent_at`.
            received_at = self._clock.now()
            if len(data) > MAX_BODY or not response.isclosed():
                self.close()
            if received_at - sent_at > timedelta(milliseconds=TIMEOUT_MS):
                self.close()
                return finish(CallOutcome(sent_at, None, None, None, None, "timeout"))
            latency = (received_at - sent_at) / timedelta(milliseconds=1)
            return finish(CallOutcome(sent_at, received_at, latency, response.status, data, None))

    def _failed(self, error: Exception, sent_at, finish, lock) -> "CallOutcome":
        """Fail closed; messages are dropped."""
        timed_out = isinstance(error, TimeoutError) or (
            sent_at is not None
            and self._clock.now() - sent_at >= timedelta(milliseconds=TIMEOUT_MS)
        )
        self.close()
        if timed_out:
            reason = "timeout"
        elif isinstance(error, OSError | http.client.HTTPException):
            reason = "connection_error"
        else:
            reason = f"client_error:{error_class(error)}"
        with lock:
            return finish(CallOutcome(sent_at, None, None, None, None, reason))


class Send:
    """One request being written without ever blocking (T-0013)."""

    def __init__(self, sock, sent_at: datetime, data: bytes):
        self.sock, self.sent_at = sock, sent_at
        self._left = memoryview(data)
        if data:
            sock.settimeout(0)

    def push(self) -> bool:
        """Write what the socket takes now. True once all of it is written."""
        if not self._left:
            return True
        try:
            while self._left:
                self._left = self._left[self.sock.send(self._left) :]
        except (ssl.SSLWantWriteError, ssl.SSLWantReadError, BlockingIOError):
            return False
        self.sock.settimeout(TIMEOUT_MS / 1000)  # the answer is read with a deadline
        return True


def _shutdown(sock) -> None:
    """The total deadline: a socket timeout alone is per read."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, AttributeError):
        pass
