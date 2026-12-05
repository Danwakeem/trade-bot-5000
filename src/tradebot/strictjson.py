"""The one JSON reader for every file the evaluator and the dashboard read.

A duplicate key at any level, malformed text or a wrong shape raises `IntegrityError`, and
only that. Nothing is repaired, defaulted or partly accepted.

A shape is: a type or tuple of types (matched exactly, so a bool is not an int); a dict
(exactly these keys); `Open` (these keys may be present and must fit; others are ignored);
`ListOf`; or None for "any".
"""

import json


class IntegrityError(ValueError):
    """The document is not what it must be. The message holds none of its content."""


class Open(dict):
    pass


class ListOf:
    def __init__(self, item):
        self.item = item


def _object(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise IntegrityError("duplicate JSON keys")
    return out


def _fits(value, shape) -> bool:
    if shape is None:
        return True
    if isinstance(shape, Open):
        return type(value) is dict and all(
            _fits(value[k], s) for k, s in shape.items() if k in value
        )
    if isinstance(shape, dict):
        return (
            type(value) is dict
            and set(value) == set(shape)
            and all(_fits(value[k], s) for k, s in shape.items())
        )
    if isinstance(shape, ListOf):
        return type(value) is list and all(_fits(v, shape.item) for v in value)
    return type(value) in (shape if isinstance(shape, tuple) else (shape,))


def loads(raw: str | bytes, shape=None):
    try:
        value = json.loads(raw, object_pairs_hook=_object)
    except IntegrityError:
        raise
    except Exception:
        raise IntegrityError("malformed JSON") from None
    if not _fits(value, shape):
        raise IntegrityError("unexpected shape")
    return value


NONE = type(None)
# An after-close coverage record. Its first, sealing-time form has only some of these.
COVERAGE = Open(
    session=str,
    completion_log_sha256=(str, NONE),
    retried_after=ListOf(str),
    download_complete=bool,
    seal_ok=bool,
    sample_day=bool,
    resolved=bool,
    completed=bool,
    unsealable=bool,
)
