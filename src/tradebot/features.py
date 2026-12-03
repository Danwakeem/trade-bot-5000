"""The D-0005 price features. All definitions live here so they are easy to swap.

Only data available at `asof` (the bar close) is used: this module filters for
itself and does not trust the caller to have cut the history.
"""

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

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


# --- The pre-registered features (edge-test plan §2) ---------------------------------
#
# Everything above this line is the T-0002 harness version, used only by `engine.py`.
# The plan's version is `plan_features` / `snapshot_case`.

PLAN_FEATURES = (
    "ret_1m_bps",
    "ret_5m_bps",
    "ret_15m_bps",
    "vol_1m_bps",
    "spread_bps",
    "rel_volume_5m",
    "minutes_since_open",
    "vwap_dist_bps",
)
FRESH_NS = 5_000_000_000  # plan §0
EARLIER_SESSIONS = 20
MIN_EARLIER_SESSIONS = 15


@dataclass(frozen=True)
class SnapshotQuote:
    """`Q_i` (plan §1.7): the exchange time and receipt time are in integer nanoseconds."""

    t_ns: int
    received_ns: int
    bid: Decimal
    ask: Decimal


def valid_quote(bid: Decimal, ask: Decimal) -> bool:
    """Plan §0, compared exactly."""
    return bid.is_finite() and ask.is_finite() and bid > 0 and ask >= bid


def volume_5m(volumes: Mapping[int, float], i: int) -> float:
    """`Σ v_j` for `j = i-4..i`; a missing bar has no volume."""
    return sum(volumes.get(j, 0.0) for j in range(max(0, i - 4), i + 1))


def plan_features(
    bars: Mapping[int, Bar],
    quote: SnapshotQuote | None,
    i: int,
    earlier: Sequence[Mapping[int, float]],
) -> tuple[dict[str, float] | None, list[str]]:
    """The eight features of case `(i)`, or None and why they are not all defined.

    `bars` maps bar index (0 = 09:30) to today's IEX bar, already cut to what the caller
    may see; indexes after `i` are ignored. `earlier` is, oldest first, bar index to volume
    for earlier FULL sessions that had IEX data.
    """
    today = {j: b for j, b in bars.items() if 0 <= j <= i}
    missing: list[str] = []
    if i not in today:
        return None, ["no_bar_i"]
    if i < 30 or not any(j <= i - 30 for j in today):
        return None, ["no_bar_by_i_minus_30"]
    if any(not (math.isfinite(b.close) and b.close > 0) for b in today.values()):
        return None, ["bad_close"]

    closes: list[float | None] = []
    last = None
    for j in range(i + 1):
        last = today[j].close if j in today else last
        closes.append(last)

    out: dict[str, float] = {}

    def log_return(a: int, b: int) -> float:
        return math.log(closes[b] / closes[a])

    for n in (1, 5, 15):
        out[f"ret_{n}m_bps"] = round(1e4 * log_return(i - n, i), 1)
    out["vol_1m_bps"] = round(
        1e4 * statistics.stdev([log_return(j - 1, j) for j in range(i - 29, i + 1)]), 1
    )
    if quote is None or not valid_quote(quote.bid, quote.ask):
        missing.append("spread_bps")
    else:
        bid, ask = float(quote.bid), float(quote.ask)  # features are float64 (C5)
        out["spread_bps"] = round(1e4 * (ask - bid) / ((ask + bid) / 2), 1)
    history = list(earlier)[-EARLIER_SESSIONS:]
    if len(history) < MIN_EARLIER_SESSIONS:
        missing.append("rel_volume_5m")
    else:
        normal = statistics.median(volume_5m(v, i) for v in history)
        now = volume_5m({j: b.volume for j, b in today.items()}, i)
        out["rel_volume_5m"] = round(now / normal, 2) if normal != 0 else 0.0
    out["minutes_since_open"] = i + 1
    volume = sum(b.volume for b in today.values())
    vwap = sum(b.vwap * b.volume for b in today.values()) / volume if volume > 0 else 0
    if volume > 0 and vwap > 0:
        out["vwap_dist_bps"] = round(1e4 * math.log(closes[i] / vwap), 1)
    else:
        missing.append("vwap_dist_bps")
    missing += [n for n in out if not math.isfinite(out[n])]
    if missing:
        return None, missing
    return {name: out[name] for name in PLAN_FEATURES}, []


def snapshot_case(
    bars: Mapping[int, Bar],
    quote: SnapshotQuote | None,
    i: int,
    tau_ns: int,
    earlier: Sequence[Mapping[int, float]],
) -> tuple[dict[str, float] | None, list[str]]:
    """Decidability (plan §1.7 (a)): features, or None and the reasons."""
    reasons = []
    if quote is None:
        reasons.append("no_quote")
    elif quote.t_ns > tau_ns:
        reasons.append("quote_after_tau")
    elif tau_ns - quote.t_ns > FRESH_NS:
        reasons.append("stale_quote")
    elif not quote.ask > quote.bid:
        reasons.append("locked_or_crossed_quote")
    usable = quote if not reasons else None
    features, missing = plan_features(bars, usable, i, earlier)
    reasons += [m for m in missing if not (m == "spread_bps" and reasons)]
    return (None, reasons) if reasons else (features, [])
