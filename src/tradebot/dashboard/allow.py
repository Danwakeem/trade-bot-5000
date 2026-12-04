"""The allow-list: the only fields, and the only kinds of value, an API response may hold.

Everything sent as data passes `enforce`. A field that is not listed, or a value of another
kind, is an error and nothing is sent (fail closed). There is no field for P&L, a return,
a statistic, a p-value, a threshold, a score or a price, and no free text: strings are
fixed words, dates, times or served model and provider names.
"""

import math
import re

from tradebot.decision import PINNED_MODELS


class NotAllowed(Exception):
    """A response held something the allow-list does not name."""


class Count:
    """A non-negative integer."""

    def check(self, value) -> bool:
        return type(value) is int and value >= 0


class Amount:
    """A non-negative finite number: a latency in ms or a spend in USD."""

    def check(self, value) -> bool:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0


class Flag:
    def check(self, value) -> bool:
        return type(value) is bool


class Word:
    def __init__(self, *words: str):
        self.words = frozenset(words)

    def check(self, value) -> bool:
        return isinstance(value, str) and value in self.words


class Text:
    def __init__(self, pattern: str):
        self.pattern = re.compile(pattern)

    def check(self, value) -> bool:
        return isinstance(value, str) and self.pattern.fullmatch(value) is not None


class Maybe:
    """`spec`, or null."""

    def __init__(self, spec):
        self.spec = spec


COUNT, AMOUNT, FLAG = Count(), Amount(), Flag()
DATE = Text(r"\d{4}-\d{2}-\d{2}")
TIME = Text(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
# A served model or provider name: letters first, and no run of text that is not a name.
NAME = Text(r"[A-Za-z][A-Za-z0-9._:/ -]{0,79}")
MODEL = Word(*PINNED_MODELS)
DAY_STATUS = Word(
    "waiting", "running", "stalled", "closed", "recorded", "sample", "excluded",
    "pending", "unsealable", "missed", "holiday",
)  # fmt: skip
MODEL_STATUS = Word("active", "frozen", "not_tested", "unknown")
OUTCOMES = (
    "used", "timeout", "refusal", "invalid_answer", "identity_mismatch", "late",
    "http_error", "connection_error", "not_sent", "model_frozen", "other",
)  # fmt: skip
EVENTS = (
    "news_connected", "news_disconnected", "stocks_closed", "news_closed",
    "stocks_stream_error", "news_stream_error", "model_frozen", "model_not_tested",
    "model_freeze_deferred", "snapshot_missed", "snapshot_commit_not_seen_by_sigma",
    "snapshots_missed_before_start", "news_pair_dropped", "news_pairs_dropped_for_model",
    "news_queue_cleared", "classifier_failed", "other",
)  # fmt: skip

_CALLS = {"total": COUNT} | {name: COUNT for name in OUTCOMES}
_LATENCY = {"p50_ms": Maybe(AMOUNT), "p95_ms": Maybe(AMOUNT), "max_ms": Maybe(AMOUNT)}
_MODEL_DAY = {
    "model": MODEL,
    "status": MODEL_STATUS,
    "price_calls": _CALLS,
    "news_calls": _CALLS,
    "price_latency": _LATENCY,
    "news_latency": _LATENCY,
    "served": [{"served_model": NAME, "provider": NAME, "calls": COUNT}],
    "decisions": {"answered": COUNT, "unanswered": COUNT},
    "judgments": COUNT,
    "spend_usd": AMOUNT,
}
_CASES = {"records": COUNT, "decidable": COUNT, "support": COUNT, "outage": Maybe(COUNT)}
_DAY = {
    "date": DATE,
    "status": DAY_STATUS,
    "runs": COUNT,
    "cases": _CASES,
    "eligible_cases": Maybe(COUNT),
    "calls": COUNT,
    "judgments": COUNT,
    "spend_usd": AMOUNT,
    "coverage": Maybe(
        {
            "download_complete": FLAG,
            "seal_ok": FLAG,
            "execution_ok": FLAG,
            "support_ok": FLAG,
            "sample_day": FLAG,
            "symbols_passing": COUNT,
            "symbols": COUNT,
        }
    ),
}

SUMMARY = {
    "generated_at": TIME,
    "data_as_of": Maybe(TIME),
    "data_ok": FLAG,
    "today": {
        "date": DATE,
        "status": DAY_STATUS,
        "last_activity_at": Maybe(TIME),
        "day": Maybe(_DAY),
        "events": [{"event": Word(*EVENTS), "count": COUNT}],
    },
    "models": [_MODEL_DAY],  # today
    "models_all": [_MODEL_DAY],  # every recorded session
    "news": [{"model": MODEL, "today": COUNT, "total": COUNT, "dropped_pairs": COUNT}],
    "coverage": {
        "sample_days": COUNT,
        "sample_days_target": COUNT,
        # Qualifying trades come from readiness evaluations, which do not exist yet.
        "trades": Maybe(COUNT),
        "trades_target": COUNT,
    },
    "spend": {"total_usd": AMOUNT, "today_usd": AMOUNT},
    "history": [_DAY],  # newest first
}


def enforce(value, spec=None, where: str = "response"):
    """`value` unchanged if every part of it is allowed, else NotAllowed. The message names
    the place, never the value."""
    spec = SUMMARY if spec is None else spec
    if isinstance(spec, Maybe):
        return value if value is None else enforce(value, spec.spec, where)
    if isinstance(spec, dict):
        if not isinstance(value, dict) or set(value) != set(spec):
            raise NotAllowed(f"{where}: fields are not the listed ones")
        for name, inner in spec.items():
            enforce(value[name], inner, f"{where}.{name}")
        return value
    if isinstance(spec, list):
        if not isinstance(value, list):
            raise NotAllowed(f"{where}: not a list")
        for item in value:
            enforce(item, spec[0], f"{where}[]")
        return value
    if not spec.check(value):
        raise NotAllowed(f"{where}: value is not of the listed kind")
    return value
