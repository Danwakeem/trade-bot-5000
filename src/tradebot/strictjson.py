"""JSON read strictly: a duplicate key at any level refuses the whole document, so that
nothing can hide behind a later key of the same name."""

import json


def _object(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate JSON keys")
    return out


def loads(raw: str | bytes):
    return json.loads(raw, object_pairs_hook=_object)
