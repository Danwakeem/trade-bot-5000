"""Features from headline judgments (D-0018). Headline text never enters these features."""

from collections.abc import Mapping, Sequence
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
