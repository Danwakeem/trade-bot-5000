"""The founder's provisional view (plan v1.3 §6.2, D-0031): its schema and its one file.

NO AGENT MAY READ THE FILE OR PRINT ANY VALUE FROM IT. The values are never an input to a
rule, threshold, readiness evaluation or stopping decision: nothing in this repository
reads the file except the dashboard's page.

The document holds exactly the D-0031 fields. `check` refuses the WHOLE document for any
other field or value: nothing is repaired or dropped. The label and the notes on the page
are fixed text of the frontend, not data. Errors never quote a value.
"""

import json
import math
import os
import stat
from pathlib import Path

from tradebot import strictjson
from tradebot.decision import PINNED_MODELS

VARIANTS = ("no_news", "news")
STRATEGIES = ("decision", "B2", "B3", "B4")
VALUES = ("gross_bps", "spread_bps", "fees_bps", "model_bps", "net_bps")
ROW = ("strategy", "model", "variant", "trades", *VALUES)
MAX_TRADES = 1_000_000
MAX_BPS = 1e9
MAX_BYTES = 100_000


class Refused(ValueError):
    """The document is not exactly the D-0031 fields. The message holds no value."""


def default_path() -> Path:
    return Path.home() / ".config" / "trade-bot-5000" / "provisional.json"


def row_keys() -> list[tuple[str, str, str | None]]:
    """Every row there may be: each decision strategy; B2 matched to each of them; B3 and
    B4-no-news in each model's copy. B4-news waits for M1. B1 has no per-trade figure."""
    keys = [(s, m, v) for s in ("decision", "B2") for m in PINNED_MODELS for v in VARIANTS]
    keys += [("B3", m, None) for m in PINNED_MODELS]
    return keys + [("B4", m, "no_news") for m in PINNED_MODELS]


def _need(condition: bool, what: str) -> None:
    if not condition:
        raise Refused(f"provisional document refused: {what}")


def check(document) -> dict:
    """`document` itself if it is exactly right, else `Refused`."""
    _need(type(document) is dict and set(document) == {"rows"}, "top-level fields")
    rows = document["rows"]
    _need(type(rows) is list, "rows")
    allowed, seen = set(row_keys()), set()
    for row in rows:
        _need(type(row) is dict and set(row) == set(ROW), "row fields")
        _need(all(row[n] is None or type(row[n]) is str for n in ROW[:3]), "row name types")
        key = (row["strategy"], row["model"], row["variant"])
        _need(key in allowed and key not in seen, "row identity")
        seen.add(key)
        trades = row["trades"]
        _need(type(trades) is int and 0 <= trades <= MAX_TRADES, "trade count")
        values = [row[n] for n in VALUES]
        if all(v is None for v in values):
            continue  # no trades, or not computable
        _need(trades > 0, "values without trades")
        _need(
            all(type(v) is float and math.isfinite(v) and abs(v) <= MAX_BPS for v in values),
            "a value",
        )
    return document


def encode(document: dict) -> bytes:
    """The file's bytes, only of a document that passes `check`. `store.write_private`
    writes them."""
    return json.dumps(check(document), allow_nan=False).encode()


def read(path: Path) -> dict | None:
    """The checked document, or None if there is no file or anything is wrong with it."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                return None
            raw = handle.read(MAX_BYTES + 1)
        return check(strictjson.loads(raw)) if len(raw) <= MAX_BYTES else None
    except Exception:  # never let a message carry the content
        return None
