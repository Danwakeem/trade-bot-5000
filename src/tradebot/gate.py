"""The M0 gate (D-0017, edge-test plan §6.2) and where data lands.

No evaluation-window data (dated from 2026-11-17) and no shadow snapshot before a valid
`<data>/manifest/M0.json` exists. There is ONE gate: a `Permit`, made only by `authorize`.
Every writer takes one and asks it about every path, timestamp, session and snapshot
(`store.write_table`, `store.write_json`, `shadowlog.ShadowLog`), so no caller can write
window data by forgetting to check.

M0 must be a regular file, not a link, at exactly `<data>/manifest/M0.json`:

    {"manifest": "M0", "sha256": manifest_hash(body), "body": {
        "plan_commit": "<40 hex>", "exec_feed": "sip" | "iex",
        "probe_lines": ["...", "outcome: EXEC_FEED = <exec_feed> ..."],
        "panel": [the four D-0021 IDs in panel order],
        "models": {"<id>": {"endpoint_listing": [{"tag": "...", "provider_name": "..."}],
                            "tag": "...", "provider_name": "...",
                            "identity": {"model": "...", "provider": "..."} | null,
                            "not_tested": null | "<reason>"}},
        "news_entitlement": "yes" | "no",
        "pin_rule": PIN_RULE,
        "thresholds": {"<id>|no_news": T, "<id>|news": T, ... all four models, "b3": T},
        "b4_no_news": {"C": 0.001 | 0.01 | 0.1 | 1 | 10, "coefficients_sha256": "<64 hex>",
                       "threshold": T} | {"not_computable": "<reason>"}}}

    T = {"theta": <number>, "comparator": ">" | ">="} | {"not_tested": "<reason>"}

Field sets are exact. The pin must follow plan §3.4 from the listing, and a tested model's
first identity must name the pinned provider. A model with no endpoint is
`not_tested: "no endpoint"` with `[]`, and null tag, provider and identity. An untested
model, and every news strategy when entitlement is "no", has only `not_tested`
thresholds. Thetas of models and B4 are in [0, 1]. A checksum cannot prove who wrote the
file; these checks refuse a manifest that is incomplete or contradicts itself.

`--smoke` never unlocks window dates. It only runs the pipeline without M0 on pre-window
data, into `<data>/smoke/`, which can never be the evaluation data.
"""

import hashlib
import json
import math
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tradebot import provisional
from tradebot.decision import PINNED_MODELS, choose_pin

WINDOW_START = date(2026, 11, 17)  # plan §1.3
_ET = ZoneInfo("America/New_York")
WINDOW_START_NS = int(datetime(2026, 11, 17, tzinfo=_ET).timestamp()) * 1_000_000_000
SMOKE_MARKER = "SMOKE"
EVALUATION_MARKER = "EVALUATION"

# Plan §3.4, verbatim: "The listing, the chosen tag and the rule are written to M0."
PIN_RULE = (
    "- **Pinned tag:** the first entry, in list order, whose `tag` equals the model's author "
    "(`typesafe`, `cloudflare`, `liquid`, `perplexity`). If there is none, the first entry in "
    "list order.\n"
    "- **Expected provider:** that entry's `provider_name`."
)
# An append-only log is named, never given as a path: `Permit.require_call_log`.
# The only files that go into <data>/manifest/, and only through `store.write_manifest`.
MANIFEST_FILES = ("M0.json", "b4_no_news.json")
_CALL_LOG_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}")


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
    # The validated manifest body (thresholds, B4 entry), for the evaluator.
    body: dict = field(default_factory=dict, repr=False, compare=False)


def manifest_hash(body: dict) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _need(condition: bool, what: str) -> None:
    if not condition:
        raise GateError(f"M0 is not valid: {what}")


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _no_duplicates(pairs: list) -> dict:
    out = dict(pairs)
    _need(len(out) == len(pairs), "duplicate keys")
    return out


def _read_manifest(data_root: Path) -> bytes:
    """The bytes of the one file that may be M0: nothing on the way to it may be a link."""
    _need(not Path(data_root).is_symlink(), "the data directory is a link")
    root = Path(data_root).resolve()
    folder, path = root / "manifest", root / "manifest" / "M0.json"
    if not os.path.lexists(path):
        raise GateError(f"M0 does not exist ({path}); T-0006 writes it (plan §6.2)")
    _need(not folder.is_symlink(), "data/manifest is a link")
    _need(not path.is_symlink(), "M0.json is a link")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise GateError("M0 is not valid: cannot be opened") from None
    try:
        info = os.fstat(descriptor)
        _need(stat.S_ISREG(info.st_mode), "M0.json is not a regular file")
        _need(info.st_nlink == 1, "M0.json is a hard link")
        return os.read(descriptor, 10_000_000)
    finally:
        os.close(descriptor)


def _check_threshold(value, name: str, probability: bool, must_be_untested: bool) -> None:
    _need(isinstance(value, dict), name)
    if set(value) == {"not_tested"}:
        _need(_text(value["not_tested"]), name)
        return
    _need(not must_be_untested, f"{name} is fitted for a strategy that cannot be tested")
    _need(set(value) == {"theta", "comparator"}, name)
    theta = value["theta"]
    _need(type(theta) in (int, float) and math.isfinite(theta), name)
    _need(not probability or 0 <= theta <= 1, f"{name} is not a probability")
    _need(value["comparator"] in (">", ">="), name)


def _identity(value, model: str) -> tuple[str, str]:
    _need(isinstance(value, dict) and set(value) == {"model", "provider"}, f"identity of {model}")
    _need(_text(value["model"]) and _text(value["provider"]), f"identity of {model}")
    return value["model"], value["provider"]


def _model_pin(model: str, entry: dict) -> ModelPin:
    keys = {"endpoint_listing", "tag", "provider_name", "identity", "not_tested"}
    _need(isinstance(entry, dict) and set(entry) == keys, f"entry of {model}")
    not_tested, identity = entry["not_tested"], entry["identity"]
    _need(not_tested is None or _text(not_tested), f"not_tested of {model}")
    listing = entry["endpoint_listing"]
    _need(isinstance(listing, list), f"endpoint listing of {model}")
    if not_tested == "no endpoint":
        _need(listing == [] and identity is None, f"{model} has no endpoint but names one")
        _need(entry["tag"] is None and entry["provider_name"] is None, f"pin of {model}")
        return ModelPin("", "", None, not_tested)
    _need(bool(listing), f"endpoint listing of {model}")
    _need(
        all(isinstance(e, dict) and set(e) == {"tag", "provider_name"} for e in listing),
        f"endpoint listing of {model}",
    )
    pairs = [(e["tag"], e["provider_name"]) for e in listing]
    _need(all(_text(t) and _text(p) for t, p in pairs), f"endpoint listing of {model}")
    pin = (entry["tag"], entry["provider_name"])
    _need(choose_pin(pairs, model) == pin, f"pin of {model} does not follow §3.4")
    if not_tested is not None:
        if identity is not None:
            _identity(identity, model)
        return ModelPin(*pin, None, not_tested)
    pair = _identity(identity, model)
    _need(pair[1] == pin[1], f"identity of {model} is not the pinned provider")
    return ModelPin(*pin, pair, None)


def load_m0(data_root: Path) -> M0:
    raw = _read_manifest(data_root)
    try:
        document = json.loads(raw, object_pairs_hook=_no_duplicates)
        _need(set(document) == {"manifest", "sha256", "body"}, "unknown or missing fields")
        body = document["body"]
        keys = {"plan_commit", "exec_feed", "probe_lines", "panel", "models",
                "news_entitlement", "pin_rule", "thresholds", "b4_no_news"}  # fmt: skip
        _need(isinstance(body, dict) and set(body) == keys, "unknown or missing fields")
        _need(document["manifest"] == "M0", "manifest is not 'M0'")
        _need(document["sha256"] == manifest_hash(body), "hash does not match the body")
        commit = body["plan_commit"]
        _need(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "plan_commit")
        _need(len(set(commit)) > 1, "plan_commit is a placeholder")
        feed = body["exec_feed"]
        _need(feed in ("sip", "iex"), "exec_feed")
        lines = body["probe_lines"]
        _need(isinstance(lines, list) and bool(lines) and all(map(_text, lines)), "probe_lines")
        outcomes = re.findall(r"outcome: EXEC_FEED = (\w+)", "\n".join(lines))
        _need(outcomes == [feed], "probe_lines do not record this exec_feed")
        _need(body["panel"] == list(PINNED_MODELS), "panel is not the D-0021 panel")
        _need(body["news_entitlement"] in ("yes", "no"), "news_entitlement")
        _need(body["pin_rule"] == PIN_RULE, "pin_rule is not the rule of plan §3.4")
        _need(set(body["models"]) == set(PINNED_MODELS), "models")
        models = {m: _model_pin(m, body["models"][m]) for m in PINNED_MODELS}
        thresholds = body["thresholds"]
        names = {f"{m}|{v}" for m in PINNED_MODELS for v in ("no_news", "news")} | {"b3"}
        _need(isinstance(thresholds, dict) and set(thresholds) == names, "thresholds")
        untested = {m for m, pin in models.items() if pin.not_tested}
        for name in names:
            model, _, variant = name.partition("|")
            cannot = model in untested or (variant == "news" and body["news_entitlement"] == "no")
            _check_threshold(thresholds[name], f"threshold {name}", name != "b3", cannot)
        b4 = body["b4_no_news"]
        _need(isinstance(b4, dict), "b4_no_news")
        if set(b4) == {"not_computable"}:
            _need(_text(b4["not_computable"]), "b4_no_news")
        else:
            _need(set(b4) == {"C", "coefficients_sha256", "threshold"}, "b4_no_news")
            _need(type(b4["C"]) in (int, float) and b4["C"] in (0.001, 0.01, 0.1, 1, 10), "b4 C")
            digest = b4["coefficients_sha256"]
            _need(re.fullmatch(r"[0-9a-f]{64}", digest) is not None, "b4 coefficient hash")
            _check_threshold(b4["threshold"], "b4 threshold", True, False)
        entitled = body["news_entitlement"] == "yes"
        return M0(document["sha256"], feed, entitled, models, body)
    except GateError:
        raise
    except Exception:
        raise GateError("M0 is not valid: unreadable or missing fields") from None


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
    if paths.root.is_symlink():
        raise GateError("the data directory is a link")
    mine, other = (SMOKE_MARKER, EVALUATION_MARKER) if smoke else (EVALUATION_MARKER, SMOKE_MARKER)
    if smoke:
        real = Paths(Path(root), False)
        for directory in (paths.shadow, paths.market):
            if _inside(directory, real.shadow) or _inside(directory, real.market):
                raise GateError("the smoke directory resolves into the evaluation data")
    for directory in (paths.shadow, paths.market):
        manifest = paths.base / "manifest"
        if _inside(directory, manifest) or _inside(directory / SMOKE_MARKER, manifest):
            raise GateError(f"{directory} resolves into the manifest directory")
        directory.mkdir(parents=True, exist_ok=True)
        if (directory / other).exists():
            raise GateError(f"{directory} belongs to {other.lower()} runs")
        (directory / mine).touch()
    if paths.log.is_symlink() or (paths.log.exists() and os.stat(paths.log).st_nlink != 1):
        # A symlink or hard link could point one kind of run at the other's log.
        raise GateError("the decision log is a link; refusing to open it")
    return paths


def _refuse_links_and_manifest(path: Path, base: Path) -> None:
    """Walk from `base` to `path`: no component may be a symlink, and the real path of
    none may be the manifest directory or under it (ignoring case, as macOS does)."""
    full, root = Path(path).absolute(), Path(base).absolute()
    if full.parts[: len(root.parts)] != root.parts or ".." in full.parts[len(root.parts) :]:
        raise GateError(f"refusing to write outside {base}")
    manifest = [p.casefold() for p in Path(os.path.realpath(root / "manifest")).parts]
    current = root
    for part in ("", *full.parts[len(root.parts) :]):
        current = current / part
        if os.path.islink(current):
            raise GateError("refusing to write through a symbolic link")
        real = [p.casefold() for p in Path(os.path.realpath(current)).parts]
        if real[: len(manifest)] == manifest:
            raise GateError("only the manifest writer may write under the manifest directory")


_ISSUED = object()


class Permit:
    """What may be written, and where. Only `authorize` makes one."""

    def __init__(self, token, paths: Paths, m0: M0 | None, refusal: str):
        if token is not _ISSUED:
            raise GateError("only gate.authorize issues permits")
        self.paths, self.m0, self._refusal = paths, m0, refusal

    @property
    def smoke(self) -> bool:
        return self.paths.smoke

    def require_m0(self) -> M0:
        if self.smoke:
            raise GateError("--smoke never touches the evaluation window or evaluation log")
        if self.m0 is None:
            raise GateError(self._refusal)
        return self.m0

    def require_days(self, days: Iterable[date]) -> None:
        if any(d >= WINDOW_START for d in days):
            self.require_m0()

    def require_ns(self, instants: Iterable[int]) -> None:
        """Exchange or receipt times, in nanoseconds, of rows about to be written."""
        if any(t >= WINDOW_START_NS for t in instants):
            self.require_m0()

    def require_times(self, values: Iterable) -> None:
        for value in values:
            if isinstance(value, datetime) and value.astimezone(UTC).astimezone(_ET).date() >= (
                WINDOW_START
            ):
                self.require_m0()

    def require_snapshot(self, day: date) -> None:
        """An evaluation snapshot always needs M0; a smoke one is pre-window only."""
        if self.smoke:
            self.require_days([day])
        else:
            self.require_m0()

    def require_path(self, path: Path) -> None:
        """Writes stay under this run's own directory, whatever links say."""
        base = self.paths.base
        if not _inside(Path(path), base):
            raise GateError(f"refusing to write outside {base}")
        _refuse_links_and_manifest(Path(path), base)
        if self.smoke:
            real = Paths(self.paths.root, False)
            if _inside(Path(path), real.shadow) or _inside(Path(path), real.market):
                raise GateError("smoke output resolves into the evaluation data")

    def require_manifest_file(self, name: str) -> Path:
        """For `store.write_manifest` alone, which only ever creates: never replaces."""
        if self.smoke or name not in MANIFEST_FILES:
            raise GateError("not a manifest file")
        base = self.paths.base
        folder = base / "manifest"
        if base.is_symlink() or folder.is_symlink() or (folder / name).is_symlink():
            raise GateError("the manifest is reached through a link")
        return folder / name

    def require_private_file(self) -> Path:
        """For `store.write_private` alone: the ONE fixed file of D-0031, under the real
        home directory. Nothing below home may be a link, and it may not lie in a git work
        tree or in the data directory. No caller can choose another path."""
        self.require_m0()
        relative = provisional.default_path().relative_to(Path.home())
        home = Path.home().resolve()
        path = home / relative
        current = home
        for part in relative.parts:
            current = current / part
            if os.path.islink(current):
                raise GateError("the private file is reached through a symbolic link")
        data = self.paths.root.resolve()
        if data in path.parents:
            raise GateError("the private file would be inside the data directory")
        if any(os.path.lexists(folder / ".git") for folder in path.parents):
            raise GateError("the private file would be inside a git work tree")
        return path

    def require_call_log(self, name: str) -> Path:
        """The only place an append-only log may be opened: `<base>/calib/calls/<name>.jsonl`,
        reached through no link. So it is never the manifest or anything dated."""
        if not isinstance(name, str) or not _CALL_LOG_NAME.fullmatch(name):
            raise GateError("not a call log name")
        base = self.paths.base
        path = base / "calib" / "calls" / f"{name}.jsonl"
        if any(p.is_symlink() for p in (base, base / "calib", path.parent, path)):
            raise GateError("the call log is reached through a link")
        self.require_path(path)
        return path


def authorize(data_root: Path, smoke: bool) -> Permit:
    """The only way to a permit. M0 is read and validated now, for evaluation runs only."""
    paths = open_paths(Path(data_root), smoke)
    m0, refusal = None, "--smoke does not use M0"
    if not smoke:
        try:
            m0 = load_m0(paths.root)
        except GateError as error:
            refusal = str(error)
    return Permit(_ISSUED, paths, m0, refusal)
