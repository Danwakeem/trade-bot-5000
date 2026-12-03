"""Generate the synthetic fixtures in tests/fixtures/market. Invented symbols and prices.

Run: uv run python tests/fixtures/make_fixtures.py
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tradebot.market import Bar, NewsItem, Quote, write_parquet

DAYS = (datetime(2026, 11, 16, 14, 30, tzinfo=UTC), datetime(2026, 11, 17, 14, 30, tzinfo=UTC))
MINUTES = 40
GAP = ("SYNB", 1, 30)  # symbol, day, minute with no bar
STALE = ("SYNB", 1, 35)  # the quote for this bar is 30 s old
WIDE = (1, 23)  # day, minute of one bar wide enough to hold both stop and target


def build() -> dict[str, list]:
    bars, quotes = [], []
    for symbol, base in (("SYNA", 100.0), ("SYNB", 50.0)):
        for day, opened in enumerate(DAYS):
            price = base
            for minute in range(MINUTES):
                ts = opened + timedelta(minutes=minute)
                # Rising with a wobble, then falling: enough to trade and to be stopped out.
                step = 0.0008 if minute < 26 else -0.0006
                start, price = price, price * (1 + step + (0.0002 if minute % 3 == 0 else -0.0001))
                # The longer lower wick lets a resting limit fill in a rising market.
                high, low = max(start, price) * 1.0004, min(start, price) * 0.9985
                if (day, minute) == WIDE:
                    high, low = price * 1.006, price * 0.994
                bar = Bar(
                    symbol,
                    ts,
                    round(start, 4),
                    round(high, 4),
                    round(low, 4),
                    round(price, 4),
                    1000.0 + 10 * minute + 100 * day,
                    round((high + low + price) / 3, 4),
                )
                age = 30 if (symbol, day, minute) == STALE else 1
                quoted = bar.closes_at - timedelta(seconds=age)
                quotes.append(Quote(symbol, quoted, round(price - 0.01, 4), round(price + 0.01, 4)))
                if (symbol, day, minute) != GAP:
                    bars.append(bar)

    def item(news_id, symbol, minute, headline):
        received = DAYS[1] + timedelta(minutes=minute, seconds=20)
        created = received - timedelta(minutes=3)
        return NewsItem(news_id, symbol, created, received, headline, "Synthetic summary.")

    news = [
        item("n1", "SYNA", 18, "SYNTHETIC: Example Co raises outlook"),
        item("n2", "SYNB", 20, "SYNTHETIC: a headline the fake model will refuse"),
    ]
    return {"bars": bars, "quotes": quotes, "news": news}


def write(directory: Path) -> None:
    for name, rows in build().items():
        write_parquet(directory, name, rows)


if __name__ == "__main__":
    write(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "market")
