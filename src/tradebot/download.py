"""Historical bars, quotes and news into `<data>/market/`: resumable and idempotent.

A unit is (kind, feed, symbol, date). It is written only after every page arrived, and a
unit with its sidecar is never downloaded again. Window dates need M0 (`gate`).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from tradebot import store
from tradebot.alpaca_data import DownloadError
from tradebot.gate import WINDOW_START, Paths, require_dates
from tradebot.market import ET

KINDS = ("bars", "quotes", "news")
FEEDS = ("iex", "sip")


@dataclass(frozen=True)
class Unit:
    kind: str
    feed: str  # "" for news
    symbol: str
    day: date

    def path(self, paths: Paths) -> Path:
        base = paths.market / self.kind
        if self.feed:
            base /= f"feed={self.feed}"
        return base / f"date={self.day.isoformat()}" / f"{self.symbol}.parquet"

    def sidecar(self, paths: Paths) -> Path:
        return self.path(paths).with_suffix(".json")

    def done(self, paths: Paths) -> bool:
        return self.sidecar(paths).is_file() and self.path(paths).is_file()


def units(
    kinds: Sequence[str], feeds: Sequence[str], symbols: Sequence[str], days: Sequence[date]
) -> list[Unit]:
    out = []
    for day in days:
        for kind in kinds:
            for feed in ("",) if kind == "news" else feeds:
                out += [Unit(kind, feed, symbol, day) for symbol in symbols]
    return out


def _stamp(day: date, at: time) -> str:
    return datetime.combine(day, at, ET).isoformat()


def _params(unit: Unit) -> dict:
    if unit.kind == "news":
        return {
            "symbols": unit.symbol,
            "start": _stamp(unit.day, time(0)),
            "end": _stamp(unit.day, time(23, 59, 59)),
            "limit": 50,
            "sort": "asc",
        }
    params = {
        "symbols": unit.symbol,
        "start": _stamp(unit.day, time(9, 30)),
        # `end` is inclusive. Bars start at most at 15:59; quotes run to the close.
        "end": _stamp(unit.day, time(15, 59) if unit.kind == "bars" else time(16, 0)),
        "feed": unit.feed,
        "limit": 10_000,
        "sort": "asc",
    }
    if unit.kind == "bars":
        params |= {"timeframe": "1Min", "adjustment": "raw"}
    return params


def _rows(unit: Unit, page: list, seq: int) -> list[tuple]:
    if unit.kind == "bars":
        out = []
        for r in page:
            ns = store.parse_ns(r["t"])
            values = (r["o"], r["h"], r["l"], r["c"], r["v"], r["vw"])
            out.append((unit.symbol, ns, *map(float, values), ns))
        return out
    if unit.kind == "quotes":
        out = []
        for n, r in enumerate(page):
            ns = store.parse_ns(r["t"])
            bid, ask = float(r["bp"]), float(r["ap"])
            sizes = (float(r.get("bs", 0)), float(r.get("as", 0)))
            out.append((unit.symbol, ns, bid, ask, ns, seq + n, *sizes))
        return out
    return [
        (
            str(r["id"]),
            unit.symbol,
            store.parse_ns(r["created_at"]),
            store.parse_ns(r["updated_at"]),
            r.get("headline") or "",
            r.get("summary") or "",
        )
        for r in page
    ]


_COLUMNS = {"bars": store.BARS, "quotes": store.QUOTES, "news": store.NEWS_HISTORY}


def download_unit(unit: Unit, source, paths: Paths) -> int:
    """Fetch every page and write them. Returns the row count."""
    require_dates(paths.root, [unit.day], paths.smoke)
    pages = 0
    # A pre-window article updated inside the window is window data: leave it out.
    limit = None
    if unit.kind == "news" and unit.day < WINDOW_START:
        limit = store.to_ns(datetime.combine(WINDOW_START, time(0), ET))

    def batches():
        nonlocal pages
        seq = 0
        for page in source.pages(unit.kind, _params(unit)):
            try:
                rows = _rows(unit, page, seq)
            except (KeyError, TypeError, ValueError, AttributeError):
                raise DownloadError("malformed record") from None
            pages += 1
            seq += len(rows)
            if limit:
                rows = [r for r in rows if r[2] < limit and r[3] < limit]
            yield rows

    columns = _COLUMNS[unit.kind]
    count = store.write_table(unit.path(paths), columns, batches(), spill=True)
    store.write_json(unit.sidecar(paths), {"pages": pages, "rows": count, "complete": True})
    return count


def download(wanted: Sequence[Unit], source, paths: Paths, report=print) -> dict:
    """Download what is missing. The gate is checked for the whole request first, so a
    refused request fetches nothing. `source` may be a function returning the source."""
    require_dates(paths.root, [u.day for u in wanted], paths.smoke)
    counts = {"downloaded": 0, "skipped": 0, "failed": 0}
    for unit in wanted:
        if unit.done(paths):
            counts["skipped"] += 1
            continue
        if callable(source):
            source = source()
        try:
            rows = download_unit(unit, source, paths)
        except DownloadError as error:
            counts["failed"] += 1
            report(f"FAILED {unit.kind} {unit.feed} {unit.symbol} {unit.day}: {error}")
            continue
        counts["downloaded"] += 1
        report(f"ok {unit.kind} {unit.feed} {unit.symbol} {unit.day}: {rows} rows")
    return counts


def days_between(start: date, end: date) -> list[date]:
    """Weekdays; a holiday simply yields empty files."""
    out = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out
