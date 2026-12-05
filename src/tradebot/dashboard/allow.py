"""The typed allow-list: the only fields, and the only values, an API response may hold.

Every outgoing JSON and SSE payload passes `sanitize`. A field that is not listed, or a
value outside its type and range, is dropped and counted. There is no field for P&L, a
return, a statistic, a p-value, a threshold, a score or a price, and no free text: strings
are fixed words, real ISO dates and times, panel model IDs, and served identities that equal
the one M0 pinned for that model.

A type cannot tell a result from an activity number that lies in the same range; the
ranges are as tight as the activity allows.

The one exception is the founder's provisional page (D-0031), which is not part of this
summary: `tradebot.provisional` is its own exact schema, which refuses rather than drops.
"""

import math
import re
from collections.abc import Mapping
from datetime import date, datetime

from tradebot.decision import PINNED_MODELS

MAX_COUNT = 100_000_000
MAX_CASES = 3900  # 10 symbols x 390 minutes
MAX_LATENCY_MS = 10_000.0  # a call is cut off at 1,500 ms (D-0003)
MAX_CALL_USD = 0.01  # a call costs about $0.00003 (plan 8.4)
MAX_SPEND_USD = 1000.0
MARKERS = ("mismatch", "unknown")
FIRST_DAY, LAST_DAY = date(2026, 1, 1), date(2029, 12, 31)


class Int:
    def __init__(self, high: int = MAX_COUNT):
        self.high = high

    def check(self, value) -> bool:
        return type(value) is int and 0 <= value <= self.high


class Bounded:
    """A finite number in [0, high]."""

    def __init__(self, high: float):
        self.high = high

    def check(self, value) -> bool:
        return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= self.high


class Flag:
    def check(self, value) -> bool:
        return type(value) is bool


class Word:
    def __init__(self, *words: str):
        self.words = frozenset(words)

    def check(self, value) -> bool:
        return isinstance(value, str) and value in self.words


class IsoDate:
    def check(self, value) -> bool:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return False
        try:
            return FIRST_DAY <= date.fromisoformat(value) <= LAST_DAY
        except ValueError:
            return False


class IsoTime:
    def check(self, value) -> bool:
        if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value
        ):
            return False
        try:
            return FIRST_DAY <= datetime.fromisoformat(value).date() <= LAST_DAY
        except ValueError:
            return False


class Maybe:
    """`spec`, or null."""

    def __init__(self, spec):
        self.spec = spec


class Served:
    """A served identity: exactly one of the pairs M0 pinned, or the same marker twice."""

    FIELDS = {"served_model", "provider", "calls"}


COUNT, CASE_COUNT, FLAG = Int(), Int(MAX_CASES), Flag()
LATENCY = Bounded(MAX_LATENCY_MS)
SPEND = Bounded(MAX_SPEND_USD)
DATE, TIME = IsoDate(), IsoTime()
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
_LATENCY = {"p50_ms": Maybe(LATENCY), "p95_ms": Maybe(LATENCY), "max_ms": Maybe(LATENCY)}
_MODEL_DAY = {
    "model": MODEL,
    "status": MODEL_STATUS,
    "price_calls": _CALLS,
    "news_calls": _CALLS,
    "price_latency": _LATENCY,
    "news_latency": _LATENCY,
    "served": [Served()],
    "decisions": {"answered": COUNT, "unanswered": COUNT},
    "judgments": COUNT,
    "spend_usd": SPEND,
}
_CASES = {
    "records": CASE_COUNT,
    "decidable": CASE_COUNT,
    "support": CASE_COUNT,
    "outage": Maybe(CASE_COUNT),
}
_DAY = {
    "date": DATE,
    "status": DAY_STATUS,
    "runs": COUNT,
    "cases": _CASES,
    "eligible_cases": Maybe(CASE_COUNT),
    "calls": COUNT,
    "judgments": COUNT,
    "spend_usd": SPEND,
    "coverage": Maybe(
        {
            "download_complete": FLAG,
            "seal_ok": FLAG,
            "execution_ok": FLAG,
            "support_ok": FLAG,
            "sample_day": FLAG,
            "symbols_passing": Int(100),
            "symbols": Int(100),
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
        "trades_target": COUNT,
        # From `scripts/evaluate-sessions`. False: provisional counts, not readiness.
        "official": Maybe(FLAG),
        "strategies": [
            {
                "model": MODEL,
                "variant": Word("no_news", "news"),
                "trades": COUNT,
                "sample_days": COUNT,
            }
        ],
    },
    "spend": {"total_usd": SPEND, "today_usd": SPEND},
    "history": [_DAY],  # newest first
    "dropped": COUNT,  # source values and fields left out because they failed these checks
}


_BAD = object()


class _Check:
    def __init__(self, identities: Mapping[str, tuple[str, str]]):
        self.pairs = set(identities.values()) | {(m, m) for m in MARKERS}
        self.dropped = 0

    def drop(self):
        self.dropped += 1
        return _BAD

    def value(self, value, spec):
        """The checked copy of `value`, or _BAD. A list leaves out a bad element whole; an
        object outside a list keeps its shape, with null where a value was dropped."""
        if isinstance(spec, Maybe):
            return None if value is None else self.value(value, spec.spec)
        if isinstance(spec, Served):
            if not (
                isinstance(value, dict)
                and set(value) == Served.FIELDS
                and isinstance(value["served_model"], str)
                and isinstance(value["provider"], str)
                and (value["served_model"], value["provider"]) in self.pairs
                and COUNT.check(value["calls"])
            ):
                return self.drop()
            return dict(value)
        if isinstance(spec, dict):
            if not isinstance(value, dict):
                return self.drop()
            self.dropped += len(set(value) - set(spec))
            out = {}
            for name, inner in spec.items():
                if name not in value:
                    out[name] = None
                    self.dropped += 1
                    continue
                checked = self.value(value[name], inner)
                out[name] = None if checked is _BAD else checked
            return out
        if isinstance(spec, list):
            if not isinstance(value, list):
                return self.drop()
            out = []
            for item in value:
                before = self.dropped
                checked = self.value(item, spec[0])
                if checked is not _BAD and self.dropped == before:
                    out.append(checked)
                elif self.dropped == before:
                    self.dropped += 1
            return out
        return value if spec.check(value) else self.drop()


def sanitize(payload: dict, identities: Mapping[str, tuple[str, str]]) -> dict:
    """What may be sent of `payload`. `identities` is M0's {model: (served, provider)}.
    `dropped` adds what was left out here to what the reader of the source already left out."""
    check = _Check(identities)
    source = payload.get("dropped") if isinstance(payload, dict) else None
    out = check.value(payload if isinstance(payload, dict) else {}, SUMMARY)
    out["dropped"] = min((source if COUNT.check(source) else 0) + check.dropped, MAX_COUNT)
    return out
