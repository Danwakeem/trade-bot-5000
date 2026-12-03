"""The M0 gate (D-0017, edge-test plan §6.2) and where data lands.

No evaluation-window data (session dates from 2026-11-17) and no shadow snapshot before a
valid manifest `<data>/manifest/M0.json` exists. T-0005 writes it; this module only checks it.

M0 file format (the minimum checked here):

    {"manifest": "M0", "sha256": manifest_hash(body), "body": {
        "plan_commit": "<40 hex>", "exec_feed": "sip" | "iex", "probe_lines": ["...", ...],
        "panel": [the four D-0021 IDs in panel order],
        "models": {"<id>": {"tag": "...", "provider_name": "...",
                            "identity": {"model": "...", "provider": "..."} | null,
                            "not_tested": null | "<reason>"}},
        "news_entitlement": "yes" | "no", "thresholds": {...}, "b4_no_news": {...}}}

`--smoke` never unlocks window dates. It only runs the pipeline without M0 on pre-window
data, into `<data>/smoke/`, which can never be the evaluation log.
"""

import hashlib
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from tradebot.decision import PINNED_MODELS

WINDOW_START = date(2026, 11, 17)  # plan §1.3
SMOKE_MARKER = "SMOKE"
EVALUATION_MARKER = "EVALUATION"


class GateError(Exception):
    """A refusal. Its message is safe to print."""


@dataclass(frozen=True)
class ModelPin:
    tag: str
    provider_name: str
    identity: tuple[str, str] | None  # I_m (plan §3.4)
    not_tested: str | None


@dataclass(frozen=True)
class M0:
    sha256: str
    exec_feed: str
    news_entitlement: bool
    models: dict[str, ModelPin]


def manifest_hash(body: dict) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _need(condition: bool, what: str) -> None:
    if not condition:
        raise GateError(f"M0 is not valid: {what}")


def _text(value) -> bool:
    return isinstance(value, str) and bool(value)


def load_m0(data_root: Path) -> M0:
    path = Path(data_root) / "manifest" / "M0.json"
    if not path.is_file():
        raise GateError(f"M0 does not exist ({path}); T-0005 writes it (plan §6.2)")
    try:
        document = json.loads(path.read_bytes())
        body = document["body"]
        _need(document["manifest"] == "M0", "manifest is not 'M0'")
        _need(document["sha256"] == manifest_hash(body), "hash does not match the body")
        _need(re.fullmatch(r"[0-9a-f]{40}", body["plan_commit"]) is not None, "plan_commit")
        _need(body["exec_feed"] in ("sip", "iex"), "exec_feed")
        _need(isinstance(body["probe_lines"], list) and bool(body["probe_lines"]), "probe_lines")
        _need(body["panel"] == list(PINNED_MODELS), "panel is not the D-0021 panel")
        _need(body["news_entitlement"] in ("yes", "no"), "news_entitlement")
        for key in ("thresholds", "b4_no_news"):
            _need(isinstance(body[key], dict) and bool(body[key]), key)
        _need(set(body["models"]) == set(PINNED_MODELS), "models")
        models = {}
        for model in PINNED_MODELS:
            entry = body["models"][model]
            not_tested, identity = entry["not_tested"], entry["identity"]
            if not_tested is None:
                _need(
                    _text(entry["tag"])
                    and _text(entry["provider_name"])
                    and isinstance(identity, dict)
                    and _text(identity.get("model"))
                    and _text(identity.get("provider")),
                    f"pin or identity of {model}",
                )
                pair = (identity["model"], identity["provider"])
            else:
                _need(_text(not_tested), f"not_tested of {model}")
                pair = None
            models[model] = ModelPin(
                entry.get("tag") or "", entry.get("provider_name") or "", pair, not_tested
            )
        return M0(document["sha256"], body["exec_feed"], body["news_entitlement"] == "yes", models)
    except GateError:
        raise
    except Exception:
        raise GateError("M0 is not valid: unreadable or missing fields") from None


def require_dates(data_root: Path, dates: Iterable[date], smoke: bool) -> M0 | None:
    """Refuse window dates without M0. Returns M0 if a window date needed it."""
    window = [d for d in dates if d >= WINDOW_START]
    if not window:
        return None
    if smoke:
        raise GateError("--smoke never touches the evaluation window (dates from 2026-11-17)")
    return load_m0(data_root)


@dataclass(frozen=True)
class Paths:
    """`<data>/` for evaluation, `<data>/smoke/` for smoke runs. Make one with `open_paths`."""

    root: Path
    smoke: bool

    @property
    def base(self) -> Path:
        return self.root / "smoke" if self.smoke else self.root

    @property
    def market(self) -> Path:
        return self.base / "market"

    @property
    def shadow(self) -> Path:
        return self.base / "shadow"

    @property
    def log(self) -> Path:
        return self.shadow / "decisions.duckdb"


def _inside(path: Path, parent: Path) -> bool:
    path, parent = path.resolve(), parent.resolve()
    return path == parent or parent in path.parents


def open_paths(root: Path, smoke: bool) -> Paths:
    """Create the directories, refusing any layout where smoke and evaluation could mix."""
    paths = Paths(Path(root), smoke)
    mine, other = (SMOKE_MARKER, EVALUATION_MARKER) if smoke else (EVALUATION_MARKER, SMOKE_MARKER)
    if smoke:
        real = Paths(Path(root), False)
        for directory in (paths.shadow, paths.market):
            if _inside(directory, real.shadow) or _inside(directory, real.market):
                raise GateError("the smoke directory resolves into the evaluation data")
    for directory in (paths.shadow, paths.market):
        directory.mkdir(parents=True, exist_ok=True)
        if (directory / other).exists():
            raise GateError(f"{directory} belongs to {other.lower()} runs")
        (directory / mine).touch()
    if paths.log.exists():
        # A symlink or hard link could point one kind of run at the other's log.
        if paths.log.is_symlink() or os.stat(paths.log).st_nlink != 1:
            raise GateError("the decision log is a link; refusing to open it")
    elif paths.log.is_symlink():
        raise GateError("the decision log is a link; refusing to open it")
    return paths
