"""Features from headline judgments (D-0018). Headline text never enters these features."""

import heapq
import math
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from tradebot.market import NewsItem

RECENT = timedelta(minutes=15)
LOOKBACK = timedelta(minutes=60)


@dataclass(frozen=True)
class Judgment:
    material_probability: float
    tone: str  # positive | negative | neutral


def visible_news(items: Sequence[NewsItem], symbol: str, asof: datetime) -> list[NewsItem]:
    """Items that had ARRIVED by `asof` and are within the lookback. `created_at` is ignored."""
    return [i for i in items if i.symbol == symbol and asof - LOOKBACK <= i.received_at <= asof]


def news_features(
    items: Sequence[NewsItem],
    judgments: Mapping[str, Judgment | None],
    symbol: str,
    asof: datetime,
    material_threshold: float,
) -> dict | None:
    """None means "no news feature".

    If any visible headline has no usable judgment (refusal, error, unknown), we cannot
    say there was no material news, so no news feature is produced at all.
    """
    material: list[tuple[NewsItem, Judgment]] = []
    for item in visible_news(items, symbol, asof):
        judgment = judgments.get(item.news_id)
        if judgment is None:
            return None
        if judgment.material_probability > material_threshold:
            material.append((item, judgment))
    recent = [j.tone for i, j in material if asof - i.received_at <= RECENT]
    last = max((i.received_at for i, _ in material), default=None)
    since = None if last is None else (asof - last) / timedelta(minutes=1)
    return {
        "material_positive_15m": "positive" in recent,
        "material_negative_15m": "negative" in recent,
        "minutes_since_material_60m": since,
    }


# --- The pre-registered judgments and news features (edge-test plan §2.1-2.2) --------
#
# Everything above this line (except `Judgment`) is the T-0002 harness version, used only
# by `engine.py`.

SYMBOLS = ("SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD")  # D-0002
PAIR_TTL = timedelta(minutes=10)  # sent only strictly before r + 10 min (C8.7)
TONE_TIE_ORDER = ("neutral", "negative", "positive")


def pick_tone(probabilities: Mapping[str, float]) -> str:
    """Highest probability; ties go to neutral, then negative, then positive."""
    best = max(probabilities[t] for t in TONE_TIE_ORDER)
    return next(t for t in TONE_TIE_ORDER if probabilities[t] == best)


@dataclass(frozen=True)
class Pair:
    article_id: int | str
    symbol: str
    headline: str  # untrusted third-party text
    received_at: datetime  # r

    def order(self) -> tuple:
        return (self.received_at, _id_order(self.article_id), self.symbol)


def _id_order(article_id) -> tuple:
    text = str(article_id)
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


@dataclass(frozen=True)
class UsableJudgment:
    """Only successful judgments exist: a failed one is absent, never neutral."""

    article_id: int | str
    symbol: str
    received_at: datetime  # r: when the headline arrived
    usable_at: datetime  # u: when the answer arrived
    material: bool
    tone: str


def judgment(pair: Pair, usable_at: datetime, noul: float, tone: Mapping) -> UsableJudgment:
    return UsableJudgment(
        pair.article_id,
        pair.symbol,
        pair.received_at,
        usable_at,
        math.isfinite(noul) and noul >= 0.5,
        pick_tone(tone),
    )


class PairQueue:
    """One queue per model. Each (article id, symbol) pair is accepted once."""

    def __init__(self, seen: Iterable[tuple] = ()):
        self._seen = {(str(a), s) for a, s in seen}
        self._heap: list = []
        self._lock = threading.Lock()

    def add(self, article_id, symbols: Iterable[str], headline: str, r: datetime) -> list[Pair]:
        added = []
        with self._lock:
            for symbol in sorted(set(symbols) & set(SYMBOLS)):
                if (str(article_id), symbol) in self._seen:
                    continue
                self._seen.add((str(article_id), symbol))
                pair = Pair(article_id, symbol, headline, r)
                heapq.heappush(self._heap, (pair.order(), pair))
                added.append(pair)
        return added

    def pop(self, now: datetime) -> tuple[Pair | None, list[Pair]]:
        """The next pair to send, and the pairs dropped for waiting 10 minutes."""
        dropped = []
        with self._lock:
            while self._heap:
                pair = heapq.heappop(self._heap)[1]
                if now - pair.received_at >= PAIR_TTL:
                    dropped.append(pair)
                    continue
                return pair, dropped
        return None, dropped

    def clear(self) -> int:
        with self._lock:
            count = len(self._heap)
            self._heap.clear()
            return count


NO_NEWS = {
    "news_material_pos_15m": 0,
    "news_material_neg_15m": 0,
    "news_material_60m": 0,
    "news_minutes_since_material": 60,  # "capped at 60"
    "news_last_material_tone": "none",
    "news_any_60m": 0,
}


def plan_news_features(judgments: Iterable[UsableJudgment], symbol: str, tau: datetime) -> dict:
    """The six features at `tau`, from judgments with `u < tau` only."""
    mine = [j for j in judgments if j.symbol == symbol and j.usable_at < tau]
    hour = [j for j in mine if j.usable_at >= tau - LOOKBACK]
    material = [j for j in hour if j.material]
    recent = [j for j in material if j.usable_at >= tau - RECENT]
    out = dict(NO_NEWS)
    out["news_material_pos_15m"] = sum(j.tone == "positive" for j in recent)
    out["news_material_neg_15m"] = sum(j.tone == "negative" for j in recent)
    out["news_material_60m"] = len(material)
    ever = [j.usable_at for j in mine if j.material]
    if ever:
        out["news_minutes_since_material"] = min(60, (tau - max(ever)) // timedelta(minutes=1))
    if material:
        latest = max(
            material,
            key=lambda j: (j.usable_at, j.received_at, _id_order(j.article_id), j.symbol),
        )
        out["news_last_material_tone"] = latest.tone
    out["news_any_60m"] = len(hour)
    return out


def is_news_bar(features: Mapping) -> bool:
    return features["news_any_60m"] >= 1


class Coverage:
    """When the news stream was connected: subscription acknowledgement to close or error."""

    def __init__(self):
        self.intervals: list[list] = []  # [start, end or None]

    @property
    def connected(self) -> bool:
        return bool(self.intervals) and self.intervals[-1][1] is None

    def acknowledged(self, at: datetime) -> None:
        if not self.connected:
            self.intervals.append([at, None])

    def lost(self, at: datetime) -> None:
        if self.connected:
            self.intervals[-1][1] = at

    def covers(self, tau: datetime, connect_at: datetime) -> bool:
        """Connected throughout `[max(08:55, tau - 60 min), tau]` (plan §1.7 (c))."""
        low = max(connect_at, tau - LOOKBACK)
        return any(start <= low and (end is None or end > tau) for start, end in self.intervals)
