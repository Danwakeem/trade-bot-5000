"""The shadow decision log (D-0010), DuckDB. Local only: never commit it (D-0016).

- `runs`: one row per start of the runner.
- `snapshots`: the snapshot record of each case written at kappa (plan §1.7 (b)).
- `calls`: every price and news call, sent or not, with class, identity, latency and usage.
- `decisions`: for every snapshotted case, each model and variant: a score, or why none.
- `judgments`: successful headline judgments only. A failure has no row here.
- `events`: stream connections, freezes, dropped pairs, clock offsets.

Times are UTC TIMESTAMPs; exact exchange times are `*_ns` integers.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from tradebot.market import DUCKDB_CONFIG

_T, _S, _I, _F, _B = "TIMESTAMP", "VARCHAR", "BIGINT", "DOUBLE", "BOOLEAN"
TABLES = {
    "runs": {
        "run_id": _S, "session": _S, "started_at": _T, "smoke": _B, "m0_sha256": _S,
        "exec_feed": _S, "news_entitlement": _B,
    },
    "snapshots": {
        "run_id": _S, "session": _S, "symbol": _S, "i": _I, "tau": _T, "kappa": _T,
        "written_at": _T, "decidable": _B, "reasons": _S, "news_covered": _B, "support": _B,
        "features": _S, "quote_t_ns": _I, "quote_received_at": _T, "bid": _F, "ask": _F,
        "bar_received_at": _T,
    },
    "calls": {
        "run_id": _S, "session": _S, "seq": _I, "kind": _S, "model": _S, "symbol": _S, "i": _I,
        "variant": _S, "article_id": _S, "tag": _S, "request_hash": _S, "features": _S,
        "sent_at": _T, "received_at": _T, "latency_ms": _F, "http_status": _I, "class": _S,
        "reason": _S, "eligible": _B, "served_model": _S, "provider": _S, "probabilities": _S,
        "score": _F, "noul": _F, "usage": _S, "outcome": _S,
    },
    "decisions": {
        "run_id": _S, "session": _S, "symbol": _S, "i": _I, "model": _S, "variant": _S,
        "score": _F, "reason": _S, "from_no_news": _B, "news_bar": _B, "call_seq": _I,
    },
    "judgments": {
        "run_id": _S, "session": _S, "model": _S, "article_id": _S, "symbol": _S,
        "received_at": _T, "usable_at": _T, "material": _B, "tone": _S,
    },
    "events": {"run_id": _S, "session": _S, "at": _T, "event": _S, "detail": _S},
}  # fmt: skip


def _adapt(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None)
    return json.dumps(value) if isinstance(value, dict | list) else value


class ShadowLog:
    def __init__(self, path: Path | str):
        self._db = duckdb.connect(str(path), config=DUCKDB_CONFIG)
        for table, columns in TABLES.items():
            spec = ", ".join(f'"{n}" {t}' for n, t in columns.items())
            self._db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({spec})")

    def add(self, table: str, *rows: dict) -> None:
        """Insert rows in one statement (and so one commit). Missing columns are NULL."""
        if not rows:
            return
        columns = TABLES[table]
        for row in rows:
            unknown = set(row) - set(columns)
            if unknown:
                raise ValueError(f"unknown column in {table}: {sorted(unknown)}")
        names = ", ".join(f'"{n}"' for n in columns)
        marks = "(" + ", ".join("?" for _ in columns) + ")"
        values = [_adapt(row.get(n)) for row in rows for n in columns]
        self._db.execute(
            f"INSERT INTO {table} ({names}) VALUES {', '.join([marks] * len(rows))}", values
        )

    def rows(self, sql: str, parameters: list | None = None) -> list[dict]:
        cursor = self._db.execute(sql, parameters or [])
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def close(self) -> None:
        self._db.close()
