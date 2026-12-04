"""A fake shadow directory with invented numbers, written like the recorder's.

`POISON_*` values sit in every column and field the dashboard must never show.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb
from plan_helpers import identity, write_m0

from tradebot.decision import PINNED_MODELS
from tradebot.market import DUCKDB_CONFIG
from tradebot.shadowlog import TABLES

DAY = "2026-12-02"  # a Wednesday
NOW = datetime(2026, 12, 2, 17, 0, tzinfo=UTC)  # 12:00 New York
MODEL = PINNED_MODELS[0]
SERVED, PROVIDER = identity(MODEL)
POISON_NUMBER = 987654.321
POISON_TEXT = "POISONVALUE"


def create(db) -> None:
    for table, columns in TABLES.items():
        spec = ", ".join(f'"{n}" {t}' for n, t in columns.items())
        db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({spec})")


def insert(db, table: str, **row) -> None:
    names = ", ".join(f'"{n}"' for n in row)
    marks = ", ".join("?" for _ in row)
    db.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(row.values()))


def call(
    db, seq, kind="price", reason=None, latency=100.0, cost=0.001, model=MODEL, session=DAY,
    served=SERVED, provider=PROVIDER,
) -> None:  # fmt: skip
    insert(
        db, "calls", run_id="r1", session=session, seq=seq, kind=kind, model=model,
        symbol="SYNA", i=30, reason=reason, latency_ms=latency, served_model=served,
        provider=provider, score=POISON_NUMBER, noul=POISON_NUMBER,
        probabilities=POISON_TEXT, features=POISON_TEXT,
        usage=json.dumps({"input_tokens": 10, "output_tokens": 0, "cost": cost}),
    )  # fmt: skip


def fill(db) -> None:
    create(db)
    insert(db, "runs", run_id="r1", session=DAY, smoke=False, m0_sha256=POISON_TEXT)
    for symbol, support in (("SYNA", True), ("SYNB", False)):
        insert(
            db, "snapshots", run_id="r1", session=DAY, symbol=symbol, i=30, decidable=True,
            support=support, features=POISON_TEXT, bid=POISON_TEXT, ask=POISON_TEXT,
            reasons=POISON_TEXT,
        )  # fmt: skip
    call(db, 1, latency=100, cost=0.001)
    call(db, 2, latency=300, cost=0.002)
    call(db, 3, reason="timeout", latency=None, served=None, provider=None, cost=0)
    call(db, 4, kind="news", reason="error_in_body")
    for reason, score in (("score", POISON_NUMBER), ("no_answer", None)):
        insert(
            db, "decisions", run_id="r1", session=DAY, symbol="SYNA", i=30, model=MODEL,
            variant="news", reason=reason, score=score,
        )  # fmt: skip
    insert(
        db, "judgments", run_id="r1", session=DAY, model=MODEL, article_id="1", symbol="SYNA",
        material=True, tone=POISON_TEXT,
    )  # fmt: skip
    for event, detail in (
        ("news_pair_dropped", f"{MODEL} 7 SYNA"),
        ("snapshot_missed", POISON_TEXT),
        (POISON_TEXT, POISON_TEXT),
    ):
        insert(db, "events", run_id="r1", session=DAY, event=event, detail=detail)


def coverage_record(sample: bool = True) -> dict:
    return {
        "session": "2026-12-01",
        "download_complete": True,
        "seal_ok": True,
        "execution_ok": sample,
        "support_ok": True,
        "sample_day": sample,
        "resolved": True,
        "eligible_cases": 3490,
        "cases": {"records": 3000, "decidable": 2500, "support": 2000, "outage": 3},
        "execution_coverage": {"SYNA": {"passes": True, "quotes": 5}, "SYNB": {"passes": False}},
        # None of these is a field of the recorder's; the dashboard must drop anything new.
        "pnl": POISON_NUMBER,
        "theta": POISON_NUMBER,
        "completion_log_sha256": POISON_TEXT,
    }


def make_shadow(root: Path) -> Path:
    write_m0(root)
    shadow = root / "shadow"
    (shadow / "coverage").mkdir(parents=True)
    with duckdb.connect(str(shadow / "decisions.duckdb"), config=DUCKDB_CONFIG) as db:
        fill(db)
    (shadow / "coverage" / "2026-12-01.json").write_text(json.dumps(coverage_record()))
    state = {"m0": POISON_TEXT, "models": {m: {"status": "active"} for m in PINNED_MODELS}}
    (shadow / "model_status.json").write_text(json.dumps(state))
    return shadow
