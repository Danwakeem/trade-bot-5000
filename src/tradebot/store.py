"""Parquet files under the data directory (D-0010). Never committed (D-0016).

This and `shadowlog` are the ONLY writers, and every write takes a gate `Permit`.

    market/bars/feed=<iex|sip>/date=<D>/<SYMBOL>.parquet     historical and final bars
    market/quotes/feed=<iex|sip>/date=<D>/<SYMBOL>.parquet   historical and execution quotes
    market/news/date=<D>/<SYMBOL>.parquet                    historical news
    shadow/recorded/date=<D>/<bars|quotes|news>/*.parquet    what the live streams delivered

Each file under market/ has a `<name>.json` beside it, written last: no sidecar, no data.
`ts` is a microsecond timestamp rounded UP, so `ts <= tau` means the same as in
nanoseconds; `ts_ns` keeps the exact value. Column names of bars, quotes and news match
`tradebot.market` where it has them.
"""

import contextlib
import fcntl
import json
import os
import stat
import tempfile
import threading
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from tradebot import redact
from tradebot.gate import GateError, Permit
from tradebot.market import DUCKDB_CONFIG

# column -> "s" text, "d" Decimal kept as its exact text, "b" bool, "i" integer,
# "t" UTC timestamp given as integer nanoseconds, "n" a Python int of any size kept as
# its exact text (sizes and volumes, C5).
BARS = {"symbol": "s", "ts": "t", "open": "d", "high": "d", "low": "d", "close": "d"}
BARS |= {"volume": "n", "vwap": "d", "ts_ns": "i"}
QUOTES = {"symbol": "s", "ts": "t", "bid": "d", "ask": "d", "ts_ns": "i", "seq": "i"}
QUOTES |= {"bid_size": "n", "ask_size": "n", "valid": "b"}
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


_SQL = {"s": "VARCHAR", "d": "VARCHAR", "n": "VARCHAR", "b": "BOOLEAN", "i": "BIGINT"}
_SQL["t"] = "TIMESTAMP WITH TIME ZONE"


def _decimal_text(value) -> str:
    if not isinstance(value, Decimal):
        raise TypeError("prices, sizes and volumes are written from Decimal only (C5)")
    return str(value)


def _frame(columns: dict[str, str], rows: list[tuple]) -> pd.DataFrame:
    known = redact.secrets()
    data = {}
    for n, (name, kind) in enumerate(columns.items()):
        values = [row[n] for row in rows]
        if kind == "t":
            micros = pd.array([(v + 999) // 1000 for v in values], dtype="int64")
            data[name] = pd.to_datetime(micros, unit="us", utc=True)
        elif kind == "s":
            clean = {v: redact.scrub(v, known) for v in set(values)}
            data[name] = pd.Series([clean[v] for v in values], dtype="str")
        elif kind == "d":
            data[name] = pd.Series([_decimal_text(v) for v in values], dtype="str")
        elif kind == "n":
            if any(type(v) is not int for v in values):
                raise TypeError("integers only: sizes and volumes are never converted (C5)")
            data[name] = pd.Series([str(v) for v in values], dtype="str")
        else:
            if kind == "i" and any(type(v) is not int for v in values):
                raise TypeError("integers only: sizes and volumes are never converted (C5)")
            dtype = {"i": "int64", "b": "bool"}[kind]
            data[name] = pd.Series(values, dtype=dtype)
    return pd.DataFrame(data)


def write_table(
    permit: Permit,
    path: Path,
    columns: dict[str, str],
    batches: Iterable[list[tuple]],
    spill: bool = False,
) -> int:
    """The one writer of market data. Atomic (a file that exists is complete); returns the
    row count. The permit is asked about the path and about every timestamp of every row.

    With `spill`, batches are staged in a scratch database on disk, so a day of quotes
    need not fit in memory. If `batches` raises, nothing is left behind."""
    permit.require_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    scratch = path.with_name(path.name + ".scratch") if spill else None
    spec = ", ".join(f'"{n}" {_SQL[k]}' for n, k in columns.items())
    select = ", ".join(f'CAST("{n}" AS {_SQL[k]})' for n, k in columns.items())
    target = str(partial).replace("'", "''")
    timed = [n for n, k in enumerate(columns.values()) if k == "t"]
    count = 0
    try:
        partial.unlink(missing_ok=True)
        if scratch:
            scratch.unlink(missing_ok=True)
        with duckdb.connect(str(scratch or ":memory:"), config=DUCKDB_CONFIG) as db:
            db.execute(f"CREATE TABLE t ({spec})")
            for rows in batches:
                if rows:
                    permit.require_ns(row[n] for row in rows for n in timed)
                    db.register("frame", _frame(columns, rows))
                    db.execute(f"INSERT INTO t SELECT {select} FROM frame")
                    db.unregister("frame")
                    count += len(rows)
            db.execute(f"COPY t TO '{target}' (FORMAT parquet)")
        os.replace(partial, path)
    finally:
        for leftover in (partial, scratch):
            if leftover:
                leftover.unlink(missing_ok=True)
    return count


def read_columns(path: Path, sql_columns: str, where: str = "TRUE", order: str = "") -> list:
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        query = f"SELECT {sql_columns} FROM read_parquet(?) WHERE {where}"
        if order:
            query += f" ORDER BY {order}"
        return db.execute(query, [str(path)]).fetchall()


def read_array(path: Path, column: str, where: str = "TRUE") -> np.ndarray:
    """One integer column, sorted, without building a Python object per row."""
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        query = f'SELECT "{column}" AS v FROM read_parquet(?) WHERE {where} ORDER BY v'
        return np.asarray(db.execute(query, [str(path)]).fetchnumpy()["v"], dtype=np.int64)


def stream_columns(
    files: list[str], sql_columns: str, where: str, order: str, batch: int = 100_000
) -> Iterator[tuple]:
    """The rows of several Parquet files, in order, without holding them all."""
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        query = f"SELECT {sql_columns} FROM read_parquet(?) WHERE {where} ORDER BY {order}"
        cursor = db.execute(query, [files])
        while rows := cursor.fetchmany(batch):
            yield from rows


def read_arrays(path: Path, sql_columns: str, where: str, order: str) -> dict:
    """Columns as arrays, in order."""
    with duckdb.connect(config=DUCKDB_CONFIG) as db:
        query = f"SELECT {sql_columns} FROM read_parquet(?) WHERE {where} ORDER BY {order}"
        return db.execute(query, [str(path)]).fetchnumpy()


def write_private(permit: Permit, content: bytes) -> None:
    """The founder's provisional file (D-0031), at the one path
    `Permit.require_private_file` gives: published atomically, mode 0600. The directory is
    opened once, never through a link, and both names are relative to it."""
    path = permit.require_private_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    staged = f".{path.name}.{os.getpid()}.{threading.get_ident()}.partial"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        descriptor = os.open(staged, flags, 0o600, dir_fd=folder)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(staged, path.name, src_dir_fd=folder, dst_dir_fd=folder)
            os.fsync(folder)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(staged, dir_fd=folder)
    finally:
        os.close(folder)


def extend_file(permit: Permit, path: Path, current: bytes, more: bytes) -> None:
    """Atomically replace `path`, which must hold exactly `current`, by `current + more`:
    never shorter, never different before the end."""
    permit.require_path(path)
    if path.read_bytes() != current:
        raise GateError(f"{path.name} changed while it was being used")
    descriptor, staged = tempfile.mkstemp(
        dir=path.parent, prefix=f"{path.name}.", suffix=".partial"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(current + more)
            handle.flush()
            os.fchmod(handle.fileno(), 0o644)
            os.fsync(handle.fileno())
        os.replace(staged, path)
    finally:
        if os.path.lexists(staged):
            os.unlink(staged)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def write_once(permit: Permit, path: Path, content: bytes) -> None:
    """Create `path` durably, or fail: an existing file is never replaced."""
    permit.require_path(path)
    _create(permit, path, content, 0o644)


def write_manifest(permit: Permit, name: str, content: bytes) -> None:
    """The only way into <data>/manifest/. It creates; it never replaces.

    The operating system enforces it: a published file is 0444 and the directory 0555, so
    nothing can create, replace or rename an entry without unlocking it on purpose. This
    unlocks only for its own publication. A directory found unlocked is an error."""
    path = permit.require_manifest_file(name)
    folder = path.parent
    publisher = os.open(folder.parent, os.O_RDONLY)
    try:
        try:
            fcntl.flock(publisher, fcntl.LOCK_EX | fcntl.LOCK_NB)  # one publisher at a time
        except BlockingIOError:
            raise GateError("another manifest publication is running") from None
        try:
            os.mkdir(folder)  # a new directory is ours to lock
        except FileExistsError:
            if os.lstat(folder).st_mode & 0o222:
                raise GateError(
                    "the manifest directory is unlocked and this run did not unlock it"
                ) from None
        try:
            os.chmod(folder, 0o755)
            _create(permit, path, content, 0o444)
        finally:
            os.chmod(folder, 0o555)
    finally:
        os.close(publisher)  # releases the lock


def _create(permit: Permit, path: Path, content: bytes, mode: int) -> None:
    """For the two writers above, which have checked `path`. The staging file is this
    call's own (O_EXCL, a fresh name), so no other writer holds it, and `os.link` fails
    if `path` exists: a failed or concurrent writer cannot touch a published file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, staged = tempfile.mkstemp(
        dir=path.parent, prefix=f"{path.name}.", suffix=".partial"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        os.link(staged, path)  # fails rather than overwrite
    finally:
        os.unlink(staged)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def _require_own_file(descriptor: int) -> None:
    """A hard link could make a log's name another file, the manifest included."""
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(descriptor)
        raise GateError("the call log is not a plain file of its own")


def append_line(permit: Permit, name: str, value) -> None:
    """Add one JSON line durably to the call log `name`. Text is scrubbed first."""
    path = permit.require_call_log(name)
    line = json.dumps(redact.scrub_value(value), allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(path, flags, 0o644)
    _require_own_file(descriptor)
    with os.fdopen(descriptor, "a") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def read_lines(permit: Permit, name: str) -> list:
    """The whole lines of the call log `name`. A last line cut off by a crash is removed
    from the file, so that the next append starts a new line."""
    path = permit.require_call_log(name)
    if not os.path.lexists(path):
        return []
    descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    _require_own_file(descriptor)
    with os.fdopen(descriptor, "rb+") as handle:
        content = handle.read()
        whole = content[: content.rfind(b"\n") + 1]
        if len(whole) != len(content):
            os.ftruncate(handle.fileno(), len(whole))
    return [json.loads(line) for line in whole.splitlines()]


def discard(permit: Permit, path: Path) -> None:
    """Remove a smoke run's own stale file."""
    if not permit.smoke:
        raise GateError("evaluation files are never removed")
    permit.require_path(path.parent)
    permit.require_path(path)
    path.unlink(missing_ok=True)


def write_json(permit: Permit, path: Path, value) -> None:
    permit.require_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.unlink(missing_ok=True)
    partial.write_text(json.dumps(redact.scrub_value(value), indent=1))
    os.replace(partial, path)


class Recorder:
    """Buffers live stream rows; `flush`, which may run on another thread, writes them as
    new part files."""

    COLUMNS = {"bars": LIVE_BARS, "quotes": LIVE_QUOTES, "news": LIVE_NEWS}

    def __init__(self, permit: Permit, directory: Path, run_id: str):
        permit.require_path(directory)
        self._permit, self._directory, self._run_id = permit, directory, run_id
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
                write_table(self._permit, self._directory / name / part, columns, [rows])
