"""The shadow decision log (D-0010), DuckDB. Local only: never commit it (D-0016).

- `runs`: one row per start of the runner.
- `snapshots`: the snapshot record of each case, computed at kappa; `support` is decided
  then. `snapshot_commits`: the stamp of its commit's return. A case with no stamp before
  sigma is an outage (plan v1.1 C8.5).
- `calls`: every price and news call, sent or not, with class, identity, latency and usage.
- `decisions`: for every snapshotted case, each model and variant: a score, or why none.
- `judgments`: successful headline judgments only. A failure has no row here.
- `events`: stream connections, freezes, dropped pairs, clock offsets.

Times are UTC TIMESTAMPs; exact exchange times are `*_ns` integers.
"""

import copy
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import duckdb

from tradebot import redact
from tradebot.gate import GateError, Permit
from tradebot.market import DUCKDB_CONFIG

_T, _S, _I, _F, _B = "TIMESTAMP", "VARCHAR", "BIGINT", "DOUBLE", "BOOLEAN"
TABLES = {
    "runs": {
        "run_id": _S, "session": _S, "started_at": _T, "smoke": _B, "m0_sha256": _S,
        "exec_feed": _S, "news_entitlement": _B,
    },
    "snapshots": {
        "run_id": _S, "session": _S, "symbol": _S, "i": _I, "tau": _T, "kappa": _T,
        "decidable": _B, "reasons": _S, "news_covered": _B, "support": _B,
        "features": _S, "quote_t_ns": _I, "quote_received_at": _T, "bid": _S, "ask": _S,
        "bar_received_at": _T,
    },
    "snapshot_commits": {  # the completion entry: when the record's commit returned
        "run_id": _S, "session": _S, "i": _I, "committed_at": _T,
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


def _adapt(value, known: set[str]):
    """Scrubbed; times as naive UTC; prices as their exact text (C5)."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None)
    if isinstance(value, Decimal):
        return str(value)
    value = redact.scrub_value(value, known)
    return json.dumps(value) if isinstance(value, dict | list) else value


class ShadowLog:
    """Opened with a permit, and every row asks it: no window session without M0, no
    evaluation snapshot without M0."""

    def __init__(self, permit: Permit):
        if not permit.smoke:
            permit.require_m0()  # the evaluation log is not written without M0
        self._permit = permit
        permit.require_path(permit.paths.log)
        self._db = duckdb.connect(str(permit.paths.log), config=DUCKDB_CONFIG)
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
            day = date.fromisoformat(row["session"])
            self._permit.require_days([day])
            if table in ("snapshots", "snapshot_commits"):
                self._permit.require_snapshot(day)
            self._permit.require_times(row.values())
        known = redact.secrets()
        names = ", ".join(f'"{n}"' for n in columns)
        marks = "(" + ", ".join("?" for _ in columns) + ")"
        values = [_adapt(row.get(n), known) for row in rows for n in columns]
        self._db.execute(
            f"INSERT INTO {table} ({names}) VALUES {', '.join([marks] * len(rows))}", values
        )

    def cursor(self) -> "ShadowLog":
        """The same log on its own DuckDB cursor, for writing from another thread."""
        other = copy.copy(self)
        other._db = self._db.cursor()
        return other

    def rows(self, sql: str, parameters: list | None = None) -> list[dict]:
        """Read only: one SELECT statement. Writes go through `add`, which asks the gate."""
        statements = self._db.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise GateError("rows() reads; it does not write")
        cursor = self._db.execute(sql, parameters or [])
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def close(self) -> None:
        self._db.close()
