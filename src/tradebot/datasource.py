"""Where the engine gets data. Replay reads recorded data; a live source is a later task."""

from bisect import bisect_right
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from tradebot.market import BAR, Bar, NewsItem, Quote, read_parquet, session_date


class DataSource(Protocol):
    def bar_closes(self) -> Iterator[datetime]: ...

    def bar(self, symbol: str, closes_at: datetime) -> Bar | None: ...

    def arrival_delay(self, symbol: str, closes_at: datetime) -> timedelta: ...

    def history(self, symbol: str, asof: datetime) -> Sequence[Bar]: ...

    def quote(self, symbol: str, asof: datetime) -> Quote | None: ...

    def news(self, symbol: str, asof: datetime) -> Sequence[NewsItem]: ...


def _by_symbol(rows) -> dict[str, tuple[list[datetime], list]]:
    out: dict = {}
    for row in sorted(rows, key=lambda r: r.ts):
        times, items = out.setdefault(row.symbol, ([], []))
        if isinstance(row, Bar) and times and times[-1] == row.ts:
            raise ValueError(f"duplicate bar for {row.symbol} at {row.ts}")
        times.append(row.ts)
        items.append(row)
    return out


class ReplayDataSource:
    """Hands out only what existed at `asof`."""

    def __init__(
        self,
        bars: Sequence[Bar],
        quotes: Sequence[Quote],
        news: Sequence[NewsItem],
        delay: timedelta = timedelta(milliseconds=100),
    ):
        self._bars = _by_symbol(bars)
        self._quotes = _by_symbol(quotes)
        self._news = sorted(news, key=lambda n: n.received_at)
        self._delay = delay

    @classmethod
    def from_directory(cls, directory: Path) -> "ReplayDataSource":
        return cls(*(read_parquet(directory, n) for n in ("bars", "quotes", "news")))

    def bar_closes(self) -> Iterator[datetime]:
        """Every minute from each day's first bar to its last, so gaps are visible (D-0009)."""
        days: dict = {}
        for times, _ in self._bars.values():
            for ts in times:
                first, last = days.get(session_date(ts), (ts, ts))
                days[session_date(ts)] = (min(first, ts), max(last, ts))
        for day in sorted(days):
            ts, last = days[day]
            while ts <= last:
                yield ts + BAR
                ts += BAR

    def bar(self, symbol, closes_at):
        times, items = self._bars.get(symbol, ([], []))
        i = bisect_right(times, closes_at - BAR) - 1
        return items[i] if i >= 0 and times[i] == closes_at - BAR else None

    def arrival_delay(self, symbol, closes_at):
        return self._delay

    def history(self, symbol, asof):
        times, items = self._bars.get(symbol, ([], []))
        return items[: bisect_right(times, asof - BAR)]

    def quote(self, symbol, asof):
        times, items = self._quotes.get(symbol, ([], []))
        i = bisect_right(times, asof)
        return items[i - 1] if i else None

    def news(self, symbol, asof):
        return [n for n in self._news if n.symbol == symbol and n.received_at <= asof]
