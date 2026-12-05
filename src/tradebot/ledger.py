"""The readiness ledger: the ONE record of what readiness has decided (plan §1.7, §7.6).

`<data>/shadow/readiness-ledger.jsonl`, one hash-chained entry per line, only ever
extended. It is created once, explicitly (`evaluate-sessions --init`): a ledger that is
missing is never read as "nothing decided". Entry kinds:

- `genesis`: the M0 it belongs to, and every session already recorded when it was made,
  with the hashes of its coverage record and seal;
- `m2`: the CAT rate, the first time M2 is seen;
- `session`: a session's state whenever it changes: retrying or resolved, its outcome,
  whether its sealed log is distrusted, the seal hash relied on and the hashes read;
- `evaluation`: one readiness evaluation (§7.6), in session order: its counts, sample and
  input hashes. It is never run again. One that finds S* has `triggers`, and nothing may
  follow it.

`<data>/shadow/readiness.json`, the counts the dashboard shows, carries the ledger's
length and head and its own hash. It decides nothing; it only shows a ledger cut short,
so either file missing or altered refuses the run.
"""

import json
from datetime import date

from tradebot import status, store, strictjson
from tradebot.gate import GateError, Permit, manifest_hash
from tradebot.strictjson import NONE, ListOf, Open

LEDGER = "readiness-ledger.jsonl"
CHECKPOINT = "readiness.json"
SESSION_STATUSES = (status.PENDING, status.SAMPLE_DAY, status.EXCLUDED, status.UNSEALABLE)

_COMMON = {"n": int, "previous": (str, NONE), "kind": str}
_HASHES = {"coverage_sha256": (str, NONE), "seal_sha256": (str, NONE)}
_BODIES = {
    "genesis": {"m0_sha256": str, "sessions": ListOf({"date": str} | _HASHES)},
    "m2": {"cat_per_share": str},
    "session": {
        "date": str,
        "status": str,
        "reason": (str, NONE),
        "distrusted": bool,
        "seal_sha256": (str, NONE),
        "read": _HASHES,
    },
    "evaluation": {
        "number": int,
        "triggers": bool,
        "strategies": ListOf(
            {"model": str, "variant": str, "trades": int, "sample_days": int, "status": str}
        ),
        "sessions": ListOf({"date": str, "number": int, "status": str}),
        "sample": ListOf({"date": str, "completion_log_sha256": str}),
        "inputs": ListOf({"date": str} | _HASHES),
    },
}


def _refused(what: str) -> GateError:
    return GateError(f"the readiness ledger cannot be trusted: {what}")


class Ledger:
    def __init__(self, permit: Permit, raw: bytes, entries: list[dict], head: str):
        self._permit, self._raw, self.entries, self.head = permit, raw, entries, head

    def evaluations(self) -> list[dict]:
        return [e for e in self.entries if e["kind"] == "evaluation"]

    @property
    def trigger(self) -> dict | None:
        """The evaluation that found S*."""
        last = self.entries[-1]
        return last if last["kind"] == "evaluation" and last["triggers"] else None

    def listed(self) -> dict[date, dict]:
        """The sessions the genesis entry found."""
        return {date.fromisoformat(e["date"]): e for e in self.entries[0]["sessions"]}

    @property
    def cat_per_share(self) -> str | None:
        return next((e["cat_per_share"] for e in self.entries if e["kind"] == "m2"), None)

    def sessions(self) -> dict[date, dict]:
        """Each session's latest recorded state."""
        out = {}
        for entry in self.entries:
            if entry["kind"] == "session":
                out[date.fromisoformat(entry["date"])] = entry
        return out

    def append(self, kind: str, **values) -> None:
        if self.trigger is not None:
            raise _refused("nothing may be decided after S*")
        body = {"n": len(self.entries), "previous": self.head, "kind": kind} | values
        line, head = _line(body)
        path = _path(self._permit, LEDGER)
        store.extend_file(self._permit, path, self._raw, line)
        self._raw, self.head = self._raw + line, head
        self.entries.append(body)

    def checkpoint(self, summary: dict) -> None:
        """Publish the counts with the ledger's position."""
        document = summary | {"ledger": {"length": len(self.entries), "head": self.head}}
        document.pop("sha256", None)
        document["sha256"] = manifest_hash(document)
        store.write_json(self._permit, _path(self._permit, CHECKPOINT), document)


def _path(permit: Permit, name: str):
    return permit.paths.shadow / name


def _line(body: dict) -> tuple[bytes, str]:
    head = manifest_hash(body)
    return (json_bytes({"sha256": head, "body": body}) + b"\n"), head


def json_bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _read(permit: Permit, name: str) -> bytes:
    path = _path(permit, name)
    if path.is_symlink():
        raise _refused(f"{name} is a link")
    try:
        return path.read_bytes()
    except OSError:
        raise _refused(f"{name} is missing or unreadable") from None


# Any of these means readiness has run before.
_OUTPUTS = (LEDGER, CHECKPOINT, "readiness-selection*", "readiness-exclusion*")


def initialise(permit: Permit, sessions: list[dict]) -> None:
    """Once. `sessions` are those already recorded. Refused if any evaluation output
    exists. After every output has been deleted on purpose, whether to start again is a
    founder decision, not something to run this for."""
    m0 = permit.require_m0()
    for name in _OUTPUTS:
        if any(permit.paths.shadow.glob(name)):
            raise _refused(f"{name} already exists; it is never started again")
    body = {"n": 0, "previous": None, "kind": "genesis", "m0_sha256": m0.sha256}
    body["sessions"] = sessions
    line, head = _line(body)
    store.write_once(permit, _path(permit, LEDGER), line)
    Ledger(permit, line, [body], head).checkpoint({})


def load(permit: Permit) -> Ledger:
    """The verified ledger, or a refusal."""
    raw = _read(permit, LEDGER)
    entries, head = [], None
    try:
        if not raw.endswith(b"\n"):
            raise _refused("it ends in the middle of an entry")
        heads = []
        for n, line in enumerate(raw[:-1].split(b"\n")):
            document = strictjson.loads(line, {"sha256": str, "body": dict})
            body = document["body"]
            kind = body.get("kind")
            fields = _BODIES.get(kind) if isinstance(kind, str) else None
            if fields is None:
                raise _refused("an unknown entry")
            strictjson.loads(line, {"sha256": str, "body": _COMMON | fields})
            if (
                body["n"] != n
                or body["previous"] != head
                or document["sha256"] != manifest_hash(body)
            ):
                raise _refused("the chain is broken")
            if (kind == "genesis") != (n == 0) or (entries and entries[-1].get("triggers")):
                raise _refused("an entry is out of place")
            if kind == "session":
                date.fromisoformat(body["date"])
                if body["status"] not in SESSION_STATUSES:
                    raise _refused("an unknown status")
            if kind == "evaluation":
                done = sum(e["kind"] == "evaluation" for e in entries)
                if body["number"] != done + 1:
                    raise _refused("an evaluation is out of order")
            if kind == "genesis":
                for listed in body["sessions"]:
                    date.fromisoformat(listed["date"])
            head = document["sha256"]
            entries.append(body)
            heads.append(head)
        if entries[0]["m0_sha256"] != permit.require_m0().sha256:
            raise _refused("it belongs to another M0")
        checkpoint = strictjson.loads(
            _read(permit, CHECKPOINT), Open(sha256=str, ledger={"length": int, "head": str})
        )
        stated = checkpoint.pop("sha256", None)
        if stated != manifest_hash(checkpoint):
            raise _refused(f"{CHECKPOINT} was altered")
        position = checkpoint["ledger"]
        if (
            not 0 < position["length"] <= len(heads)
            or heads[position["length"] - 1] != position["head"]
        ):
            raise _refused("it is shorter than, or differs from, what was published")
    except GateError:
        raise
    except Exception:
        raise _refused("it is altered or malformed") from None
    return Ledger(permit, raw, entries, head)
