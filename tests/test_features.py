"""D-0005 features: values, missing data, and no look-ahead."""

import dataclasses
import statistics
from datetime import timedelta

import pytest
from helpers import FIXTURES, bar, minute

from tradebot.datasource import ReplayDataSource
from tradebot.features import compute_features
from tradebot.market import Quote, read_parquet

ASOF = minute(21)  # close of the bar that starts at minute 20


def history():
    prior = [
        dataclasses.replace(bar(n, volume=500.0), ts=minute(n) - timedelta(days=1))
        for n in range(40)
    ]
    today = [bar(n, close=100.0 + n, volume=1000.0) for n in range(21)]
    return prior + today


def quote(at=None, bid=119.9, ask=120.1):
    return Quote("SYNA", at or ASOF - timedelta(seconds=1), bid, ask)


def test_values():
    features, missing = compute_features(history(), quote(), ASOF)
    assert missing == []
    assert features["return_1m"] == pytest.approx(120 / 119 - 1)
    assert features["return_5m"] == pytest.approx(120 / 115 - 1)
    assert features["return_15m"] == pytest.approx(120 / 105 - 1)
    returns = [(100 + n) / (99 + n) - 1 for n in range(6, 21)]
    assert features["volatility_15m"] == pytest.approx(statistics.stdev(returns))
    assert features["spread_bps"] == pytest.approx(0.2 / 120 * 10_000)
    assert features["relative_volume"] == pytest.approx(2.0)
    assert features["minutes_since_open"] == 21
    assert features["vwap_distance"] == pytest.approx(120 / 110 - 1)


def test_later_bars_cannot_change_the_features():
    before = compute_features(history(), quote(), ASOF)
    future = [bar(n, close=1_000_000.0, volume=9e9) for n in range(21, 40)]
    later_days = [dataclasses.replace(b, ts=b.ts + timedelta(days=1)) for b in future]
    assert compute_features(history() + future + later_days, quote(), ASOF) == before
    assert compute_features(future + history(), quote(), ASOF) == before


def test_a_bar_still_forming_at_asof_is_not_used():
    _, missing = compute_features(history()[:-1] + [bar(20)], quote(), ASOF - timedelta(seconds=1))
    assert missing == ["current_bar"]


def test_a_quote_after_the_close_is_not_used():
    features, missing = compute_features(
        history(), quote(at=ASOF + timedelta(milliseconds=1)), ASOF
    )
    assert missing == ["spread_bps"]
    assert "spread_bps" not in features


@pytest.mark.parametrize("bid,ask", [(0, 120), (121, 120)])
def test_a_nonsense_quote_gives_no_spread(bid, ask):
    assert compute_features(history(), quote(bid=bid, ask=ask), ASOF)[1] == ["spread_bps"]


def test_gaps_and_missing_history_are_reported_not_filled():
    gapped = [b for b in history() if b.ts != minute(15)]
    assert compute_features(gapped, quote(), ASOF)[1] == [
        "return_5m",
        "volatility_15m",
    ]
    today_only = history()[40:]
    assert compute_features(today_only, quote(), ASOF)[1] == ["relative_volume"]


def test_replay_source_gives_the_same_features_after_the_future_is_rewritten():
    bars, quotes, news = (read_parquet(FIXTURES / "market", n) for n in ("bars", "quotes", "news"))
    cut = max(b.ts for b in bars) - timedelta(minutes=15)

    def features(rows, quoted):
        data = ReplayDataSource(rows, quoted, news)
        return compute_features(data.history("SYNA", cut), data.quote("SYNA", cut), cut)

    rewritten = [dataclasses.replace(b, close=1.0, volume=1.0) if b.ts >= cut else b for b in bars]
    requoted = [dataclasses.replace(q, ask=999.0) if q.ts > cut else q for q in quotes]
    assert features(rewritten, requoted) == features(bars, quotes)
    assert features(bars, quotes)[1] == []
