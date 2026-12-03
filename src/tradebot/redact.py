"""The one place credentials are removed from text (D-0016, D-0026).

`scrub` replaces any known secret, or any 8 characters of one, with `[redacted]`. It is
applied at every way out: stdout and stderr, log records, uncaught exceptions (`guard`),
and every string written to Parquet, DuckDB or JSON (`store`, `shadowlog`). Feed text is
scrubbed on arrival too, so an echoed key is never sent on to a model.
"""

import contextlib
import logging
import os
import sys
import threading

SECRET_ENV = (
    "APCA_API_KEY_ID",
    "APCA_API_SECRET_KEY",
    "OPENROUTER_API_KEY",
    "DASHBOARD_PASSWORD",
)
MARK = "[redacted]"
FRAGMENT = 8
_registered: set[str] = set()


def register(*values: str | None) -> None:
    _registered.update(v for v in values if v)


def secrets() -> set[str]:
    found = set(_registered)
    found.update(v for name in SECRET_ENV if (v := os.environ.get(name, "").strip()))
    return {s for s in found if len(s) >= 6}


def _spans(text: str, secret: str):
    if len(secret) <= FRAGMENT:
        pieces = [secret]
    else:
        pieces = [secret[i : i + FRAGMENT] for i in range(len(secret) - FRAGMENT + 1)]
    for piece in pieces:
        start = text.find(piece)
        while start != -1:
            yield start, start + len(piece)
            start = text.find(piece, start + 1)


def scrub(text: str, known: set[str] | None = None) -> str:
    spans = sorted(s for secret in (secrets() if known is None else known)
                   for s in _spans(text, secret))  # fmt: skip
    if not spans:
        return text
    out, done = [], 0
    for start, end in spans:
        if start >= done:
            out.append(text[done:start] + MARK)
        done = max(done, end)
    return "".join(out) + text[done:]


def scrub_value(value, known: set[str] | None = None):
    """Strings anywhere inside dicts, lists and tuples."""
    known = secrets() if known is None else known
    if isinstance(value, str):
        return scrub(value, known)
    if isinstance(value, dict):
        return {scrub_value(k, known): scrub_value(v, known) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(scrub_value(v, known) for v in value)
    return value


class _Stream:
    def __init__(self, inner):
        self._inner = inner

    def write(self, text: str) -> int:
        self._inner.write(scrub(text))
        return len(text)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _safe_hook(error_type) -> None:
    # Only the class: the message and traceback may quote requests or headers.
    sys.stderr.write(f"uncaught error: {scrub(str(getattr(error_type, '__name__', 'error')))}\n")


@contextlib.contextmanager
def guard():
    """Scrub everything this process prints or logs while inside."""
    saved = sys.stdout, sys.stderr, sys.excepthook, threading.excepthook
    factory = logging.getLogRecordFactory()

    def record(*args, **kwargs):
        made = factory(*args, **kwargs)
        try:
            text = made.getMessage()
        except Exception:
            text = "unformattable log message"
        if made.exc_info:
            text += f" ({made.exc_info[0].__name__})"
        made.msg, made.args = scrub(text), None
        made.exc_info = made.exc_text = made.stack_info = None
        return made

    sys.stdout, sys.stderr = _Stream(sys.stdout), _Stream(sys.stderr)
    sys.excepthook = lambda kind, *_: _safe_hook(kind)
    threading.excepthook = lambda args: _safe_hook(args.exc_type)
    logging.setLogRecordFactory(record)
    try:
        yield
    finally:
        sys.stdout, sys.stderr, sys.excepthook, threading.excepthook = saved
        logging.setLogRecordFactory(factory)
