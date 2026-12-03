"""The DuckDB decision log (D-0010): one row per symbol per bar, whatever happened.

Timestamps are stored as UTC TIMESTAMP values. Dictionaries are stored as JSON text.
"""

import json
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from tradebot.broker import Trade
from tradebot.market import DUCKDB_CONFIG


@dataclass
class DecisionRow:
    run_id: str
    ts: datetime  # the bar close
    symbol: str
    feed: str
    model: str
    question_hash: str
    action: str = "skipped"  # order | no_trade | no_decision | skipped
    reason: str = ""
    features: dict | None = None
    served_model: str | None = None
    provider: str | None = None
    choice: str | None = None
    probabilities: dict | None = None
    alert: bool = False
    cost: float | None = None  # price question plus any news judgments made for this bar
    feature_ms: float | None = None
    model_ms: float | None = None
    submit_ms: float | None = None
    total_ms: float | None = None  # bar close to the end of the decision


@dataclass(frozen=True)
class NewsRow:
    run_id: str
    ts: datetime
    news_id: str
    symbol: str
    model: str
    question_hash: str
    reason: str | None
    served_model: str | None
    provider: str | None
    alert: bool
    cost: float | None
    latency_ms: float
    material_probability: float | None
    tone: str | None


_TYPES = {datetime: "TIMESTAMP", bool: "BOOLEAN", int: "BIGINT"}
_TYPES |= {float: "DOUBLE", float | None: "DOUBLE"}


class DecisionLog:
    def __init__(self, path: Path | str):
        self._db = duckdb.connect(str(path), config=DUCKDB_CONFIG)
        for table, cls in (("decisions", DecisionRow), ("trades", Trade), ("news", NewsRow)):
            columns = [f'"{f.name}" {_TYPES.get(f.type, "VARCHAR")}' for f in fields(cls)]
            if cls is Trade:
                columns.insert(0, '"run_id" VARCHAR')
            self._db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(columns)})")

    def decision(self, row: DecisionRow) -> None:
        self._insert("decisions", asdict(row))

    def trade(self, run_id: str, trade: Trade) -> None:
        self._insert("trades", {"run_id": run_id} | asdict(trade))

    def news(self, row: NewsRow) -> None:
        self._insert("news", asdict(row))

    def rows(self, sql: str, parameters: list | None = None) -> list[dict]:
        cursor = self._db.execute(sql, parameters or [])
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def close(self) -> None:
        self._db.close()

    def _insert(self, table: str, values: dict) -> None:
        def adapt(value):
            if isinstance(value, datetime):
                return value.astimezone(UTC).replace(tzinfo=None)
            return json.dumps(value) if isinstance(value, dict) else value

        names = ", ".join(f'"{n}"' for n in values)
        marks = ", ".join("?" for _ in values)
        self._db.execute(
            f"INSERT INTO {table} ({names}) VALUES ({marks})", [adapt(v) for v in values.values()]
        )
