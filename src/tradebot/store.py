"""Parquet files under the data directory (D-0010). Never committed (D-0016).

    market/bars/feed=<iex|sip>/date=<D>/<SYMBOL>.parquet     historical and final bars
    market/quotes/feed=<iex|sip>/date=<D>/<SYMBOL>.parquet   historical and execution quotes
    market/news/date=<D>/<SYMBOL>.parquet                    historical news
    shadow/recorded/date=<D>/<bars|quotes|news>/*.parquet    what the live streams delivered

Each file under market/ has a `<name>.json` beside it, written last: no sidecar, no data.
`ts` is a microsecond timestamp rounded UP, so `ts <= tau` means the same as in
nanoseconds; `ts_ns` keeps the exact value. Column names of bars, quotes and news match
`tradebot.market` where it has them.
"""

import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

from tradebot.market import DUCKDB_CONFIG

# column -> "s" text, "f" float, "i" integer, "t" UTC timestamp given as integer nanoseconds
BARS = {"symbol": "s", "ts": "t", "open": "f", "high": "f", "low": "f", "close": "f"}
BARS |= {"volume": "f", "vwap": "f", "ts_ns": "i"}
QUOTES = {"symbol": "s", "ts": "t", "bid": "f", "ask": "f", "ts_ns": "i", "seq": "i"}
QUOTES |= {"bid_size": "f", "ask_size": "f"}
NEWS_HISTORY = {"news_id": "s", "symbol": "s", "created_at": "t", "updated_at": "t"}
NEWS_HISTORY |= {"headline": "s", "summary": "s"}
LIVE_BARS = BARS | {"received_at": "t"}
LIVE_QUOTES = QUOTES | {"received_at": "t"}
LIVE_NEWS = NEWS_HISTORY | {"received_at": "t"}

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def to_ns(instant: datetime) -> int:
    delta = instant - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


def parse_ns(text: str) -> int:
    """An RFC 3339 timestamp to integer nanoseconds, without losing any."""
    if len(text) < 20 or text[10] != "T":
        raise ValueError("not an RFC 3339 timestamp")
    head, rest = text[:19], text[19:]
    digits = ""
    if rest.startswith("."):
        count = 1
        while count < len(rest) and rest[count].isdigit():
            count += 1
        digits, rest = rest[1:count], rest[count:]
        if not 1 <= len(digits) <= 9:
            raise ValueError("bad fraction")
    instant = datetime.fromisoformat(head + ("+00:00" if rest == "Z" else rest))
    return to_ns(instant) + int(digits.ljust(9, "0") or 0)


def write_table(path: Path, columns: dict[str, str], rows: list[tuple]) -> None:
    """Write atomically: a file that exists is complete."""
    data = {}
    for n, (name, kind) in enumerate(columns.items()):
        values = [row[n] for row in rows]
        if kind == "t":
            micros = pd.array([(v + 999) // 1000 for v in values], dtype="int64")
            data[name] = pd.to_datetime(micros, unit="us", utc=True)
        else:
            dtype = {"s": "str", "f": "float64", "i": "int64"}[kind]
            data[name] = pd.Series(values, dtype=dtype)
    frame = pd.DataFrame(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    casts = {"s": "VARCHAR", "f": "DOUBLE", "i": "BIGINT", "t": "TIMESTAMP WITH TIME ZONE"}
    select = ", ".join(f'CAST("{n}" AS {casts[k]}) AS "{n}"' for n, k in columns.items())
    target = str(partial).replace("'", "''")
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        db.register("frame", frame)
        db.execute(f"COPY (SELECT {select} FROM frame) TO '{target}' (FORMAT parquet)")
    os.replace(partial, path)


def read_columns(path: Path, sql_columns: str, where: str = "TRUE", order: str = "") -> list:
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        query = f"SELECT {sql_columns} FROM read_parquet(?) WHERE {where}"
        if order:
            query += f" ORDER BY {order}"
        return db.execute(query, [str(path)]).fetchall()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(value, indent=1))
    os.replace(partial, path)


class Recorder:
    """Buffers live stream rows; `flush`, which may run on another thread, writes them as
    new part files."""

    COLUMNS = {"bars": LIVE_BARS, "quotes": LIVE_QUOTES, "news": LIVE_NEWS}

    def __init__(self, directory: Path, run_id: str):
        self._directory, self._run_id = directory, run_id
        self._buffers: dict[str, list] = {name: [] for name in self.COLUMNS}
        self._part = 0
        self._lock = threading.Lock()
        self.counts = {name: 0 for name in self.COLUMNS}

    def add(self, name: str, row: tuple) -> None:
        with self._lock:
            self._buffers[name].append(row)
        self.counts[name] += 1

    def flush(self) -> None:
        self._part += 1
        for name, columns in self.COLUMNS.items():
            with self._lock:
                rows, self._buffers[name] = self._buffers[name], []
            if rows:
                part = f"{self._run_id}-{self._part:05d}.parquet"
                write_table(self._directory / name / part, columns, rows)
