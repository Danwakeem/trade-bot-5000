"""Market data types, Parquet schemas and loaders (D-0010, D-0018).

Layout under a data directory (gitignored `data/` for recorded data):
`bars.parquet`, `quotes.parquet`, `news.parquet`. All timestamps are
TIMESTAMP WITH TIME ZONE. A bar's `ts` is the START of its minute.
"""

from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb

ET = ZoneInfo("America/New_York")
BAR = timedelta(minutes=1)
SESSION_OPEN = time(9, 30)
SESSION_CLOSE = time(16, 0)  # early closes need the exchange calendar: a later task

# No extension may be fetched from the network behind our backs.
DUCKDB_CONFIG = {"autoinstall_known_extensions": False, "autoload_known_extensions": False}


@dataclass(frozen=True)
class Bar:
    symbol: str
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    vwap: float

    @property
    def closes_at(self) -> datetime:
        return self.ts + BAR


@dataclass(frozen=True)
class Quote:
    symbol: str
    ts: datetime
    bid: float
    ask: float


@dataclass(frozen=True)
class NewsItem:
    """`headline` and `summary` are untrusted third-party text.

    `received_at` is when the item reached the bot; nothing may use it before then.
    """

    news_id: str
    symbol: str
    created_at: datetime
    received_at: datetime
    headline: str
    summary: str


TABLES = {"bars": Bar, "quotes": Quote, "news": NewsItem}
_SQL_TYPES = {str: "VARCHAR", float: "DOUBLE", datetime: "TIMESTAMP WITH TIME ZONE"}


def write_parquet(directory: Path, name: str, rows: list) -> Path:
    columns = fields(TABLES[name])
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.parquet"
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        spec = ", ".join(f'"{c.name}" {_SQL_TYPES[c.type]}' for c in columns)
        db.execute(f"CREATE TABLE t ({spec})")
        if rows:
            marks = ", ".join("?" for _ in columns)
            db.executemany(
                f"INSERT INTO t VALUES ({marks})",
                [[getattr(r, c.name) for c in columns] for r in rows],
            )
        target = str(path).replace("'", "''")
        db.execute(f"COPY t TO '{target}' (FORMAT parquet)")
    return path


def read_parquet(directory: Path, name: str) -> list:
    """Load one table. A missing column, wrong type or NULL is an error, not a default."""
    cls = TABLES[name]
    columns = fields(cls)
    path = str(directory / f"{name}.parquet")
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        described = db.execute("DESCRIBE SELECT * FROM read_parquet(?)", [path]).fetchall()
        found = {row[0]: row[1] for row in described}
        select = []
        for c in columns:
            want, have = _SQL_TYPES[c.type], found.get(c.name)
            if have != want:
                raise ValueError(f"{name}.parquet: column {c.name!r} is {have}, want {want}")
            # Timestamps travel as integer microseconds, so no timezone library is needed.
            select.append(f'epoch_us("{c.name}")' if c.type is datetime else f'"{c.name}"')
        rows = db.execute(f"SELECT {', '.join(select)} FROM read_parquet(?)", [path]).fetchall()
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    out = []
    for row in rows:
        if any(v is None for v in row):
            raise ValueError(f"{name}.parquet: NULL value")
        values = [
            epoch + timedelta(microseconds=v) if c.type is datetime else v
            for c, v in zip(columns, row, strict=True)
        ]
        out.append(cls(*values))
    return out


def session_date(ts: datetime) -> date:
    return ts.astimezone(ET).date()


def et_time(ts: datetime) -> time:
    return ts.astimezone(ET).time()


def in_regular_hours(bar: Bar) -> bool:
    local = bar.ts.astimezone(ET)
    return local.weekday() < 5 and SESSION_OPEN <= local.time() < SESSION_CLOSE
