"""A private copy of the shadow log, so that the dashboard never touches the original.

DuckDB allows one read-write process OR several read-only ones. Even a read-only open of
`decisions.duckdb` would hold a lock that makes the recorder's (or the after-close job's)
own open fail. So the dashboard never opens it with DuckDB and never locks it: it clones
the file and its WAL as plain bytes into a temporary directory and opens the copy.

A copy taken mid-write can be torn. That only fails the dashboard's own open: the caller
keeps its last good view and tries again later.
"""

import contextlib
import ctypes
import ctypes.util
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import duckdb

from tradebot.market import DUCKDB_CONFIG

ATTEMPTS = 3
CONFIG = DUCKDB_CONFIG | {"threads": 1, "memory_limit": "256MB"}


class SnapshotError(Exception):
    """No consistent copy could be taken now."""


def _clonefile():
    if sys.platform != "darwin":
        return None
    try:
        function = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True).clonefile
    except (OSError, AttributeError):
        return None
    function.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    return function


_CLONE = _clonefile()


def _copy(source: Path, target: Path) -> None:
    """A point-in-time clone on APFS; elsewhere a plain read. Neither takes a lock."""
    if _CLONE and _CLONE(os.fsencode(source), os.fsencode(target), 0) == 0:
        os.chmod(target, 0o600)
        return
    shutil.copyfile(source, target)


def stamp(path: Path) -> tuple:
    """Changes whenever the log or its WAL does. (None, None) when there is no log."""
    out = []
    for file in (path, wal(path)):
        try:
            info = file.stat()
            out.append((info.st_ino, info.st_size, info.st_mtime_ns))
        except FileNotFoundError:
            out.append(None)
    return tuple(out)


def wal(path: Path) -> Path:
    return path.with_name(path.name + ".wal")


@contextlib.contextmanager
def opened(log: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    """A connection to a fresh copy of `log`, removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="tradebot-dashboard-") as folder:
        copy = Path(folder) / log.name
        for _ in range(ATTEMPTS):
            before = stamp(log)
            for file in (copy, wal(copy)):
                file.unlink(missing_ok=True)
            try:
                _copy(log, copy)
                if before[1] is not None:
                    _copy(wal(log), wal(copy))
            except FileNotFoundError:
                continue  # a checkpoint removed the WAL between the stat and the copy
            # The main file is rewritten only by a checkpoint; the WAL may keep growing.
            if stamp(log)[0] == before[0]:
                break
        else:
            raise SnapshotError("the log kept changing")
        # The COPY is opened read-write, so DuckDB can replay its WAL.
        db = duckdb.connect(str(copy), config=CONFIG)
        try:
            yield db
        finally:
            db.close()
