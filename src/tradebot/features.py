"""The D-0005 price features. All definitions live here so they are easy to swap.

Only data available at `asof` (the bar close) is used: this module filters for
itself and does not trust the caller to have cut the history.
"""

import math
import statistics
from collections.abc import Sequence
from datetime import datetime, timedelta

from tradebot.market import BAR, ET, SESSION_OPEN, Bar, Quote, et_time, session_date

RETURN_MINUTES = (1, 5, 15)
VOLATILITY_MINUTES = 15
RELATIVE_VOLUME_DAYS = 20


def compute_features(
    bars: Sequence[Bar], quote: Quote | None, asof: datetime
) -> tuple[dict[str, float], list[str]]:
    """Features for the bar closing at `asof`, and the names of any that cannot be computed.

    `bars` is one symbol's history. A feature is never filled in with a guess.
    """
    known = {b.ts: b for b in bars if b.closes_at <= asof}
    current = known.get(asof - BAR)
    if current is None or current.close <= 0:
        return {}, ["current_bar"]
    today = session_date(current.ts)
    features: dict[str, float] = {}
    missing: list[str] = []

    def put(name: str, value: float | None) -> None:
        if value is None or not math.isfinite(value):
            missing.append(name)
        else:
            features[name] = value

    def close_ago(minutes: int) -> float | None:
        bar = known.get(current.ts - timedelta(minutes=minutes))
        if bar is None or session_date(bar.ts) != today or bar.close <= 0:
            return None
        return bar.close

    for n in RETURN_MINUTES:
        then = close_ago(n)
        put(f"return_{n}m", None if then is None else current.close / then - 1)

    # Sample standard deviation of the last 15 one-minute returns.
    closes = [close_ago(n) for n in range(VOLATILITY_MINUTES, -1, -1)]
    if any(c is None for c in closes):
        put("volatility_15m", None)
    else:
        returns = [b / a - 1 for a, b in zip(closes, closes[1:], strict=False)]
        put("volatility_15m", statistics.stdev(returns))

    if quote is None or quote.ts > asof or not 0 < quote.bid <= quote.ask:
        put("spread_bps", None)
    else:
        put("spread_bps", (quote.ask - quote.bid) / ((quote.ask + quote.bid) / 2) * 10_000)

    # Volume against the mean for the same New York minute on earlier days.
    minute = et_time(current.ts)
    earlier = sorted(
        (b for b in known.values() if session_date(b.ts) < today and et_time(b.ts) == minute),
        key=lambda b: b.ts,
    )[-RELATIVE_VOLUME_DAYS:]
    normal = statistics.fmean(b.volume for b in earlier) if earlier else 0
    put("relative_volume", current.volume / normal if normal > 0 else None)

    local = current.closes_at.astimezone(ET)
    opened = local.replace(hour=SESSION_OPEN.hour, minute=SESSION_OPEN.minute, second=0)
    put("minutes_since_open", (local - opened) / timedelta(minutes=1))

    session = [
        b for b in known.values() if session_date(b.ts) == today and et_time(b.ts) >= SESSION_OPEN
    ]
    volume = sum(b.volume for b in session)
    vwap = sum(b.vwap * b.volume for b in session) / volume if volume > 0 else 0
    put("vwap_distance", current.close / vwap - 1 if vwap > 0 else None)

    return features, missing
