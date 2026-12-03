"""Calibration, the B4-no-news fit and the M0 freeze manifest (plan §3.4, §5.5, §6).

One entry point, `scripts/calibrate`, re-runnable: downloads skip what exists, a recorded
model call is never repeated, and M0 is written once and never replaced. NO ORDERS.

Everything printed is counts, statuses, served identities, spend and hashes. Thresholds,
coefficients, scores and prices go only under the gitignored data directory (D-0016).
"""

import argparse
import hashlib
import json
import logging
import math
import os
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from tradebot import b4, redact, store
from tradebot import calibdata as data
from tradebot.alpaca_data import AlpacaData, DownloadError
from tradebot.clock import SteadyClock
from tradebot.decision import (
    PINNED_MODELS,
    PersistentCaller,
    api_get,
    classify,
    endpoints_path,
    pin_endpoint,
)
from tradebot.gate import GateError, Permit, authorize, load_m0, manifest_hash
from tradebot.news import Pair, is_news_bar, judgment, plan_news_features
from tradebot.question import news_request, price_request
from tradebot.shadow import default_data, openrouter_key, require_budget
from tradebot.strategies import Momentum, choose_threshold

Q = 0.01  # §6.1
MIN_VALID = 1000
BUDGET_STOP_USD = 4.0  # the contract's stop
REPROJECT_EVERY = 1000
MAX_CONSECUTIVE_FAILURES = 25
INPUT_USD_PER_TOKEN = {  # §8.4
    "typesafe/jev-1.14": 0.042e-6,
    "cloudflare/clef-flash": 0.038e-6,
    "liquid/d1.2": 0.020e-6,
    "perplexity/pplx-decider-v1.2": 0.020e-6,
}
ASSUMED_TOKENS = {"price": 600, "news": 300}
ASSUMED_NEWS_BAR_SHARE = 0.3
PIN_RULE = (
    "plan §3.4: the first endpoint entry, in list order, whose tag equals the model's author; "
    "otherwise the first entry"
)
ROOT = Path(__file__).parents[2]
PLAN = "docs/research/edge-test-plan.md"
PLAN_COMMIT = "017d96c"  # v1.1, as pre-registered


class Stop(Exception):
    """The run must stop and be reported. The message is safe to print."""


# --- the call log --------------------------------------------------------------------


class CallLog:
    """One append-only JSON line per attempted call of one model."""

    def __init__(self, permit: Permit, model: str):
        self.path = permit.paths.base / "calib" / "calls" / f"{model.replace('/', '__')}.jsonl"
        permit.require_path(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.records: dict[str, dict] = {}
        if self.path.exists():
            text = self.path.read_bytes()
            whole = text[: text.rfind(b"\n") + 1]
            if len(whole) != len(text):  # a line cut off by a crash: that call is redone
                os.truncate(self.path, len(whole))
            for line in whole.splitlines():
                record = json.loads(line)
                self.records[record["key"]] = record

    def add(self, record: dict) -> None:
        record = redact.scrub_value(record)
        with self.path.open("a") as out:
            out.write(json.dumps(record, allow_nan=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
        self.records[record["key"]] = record


def price_key(case: data.Case, variant: str) -> str:
    return f"price|{case.session.isoformat()}|{case.i}|{case.symbol}|{variant}"


def news_key(pair: Pair) -> str:
    return f"news|{pair.article_id}|{pair.symbol}"


# --- identity and pins ---------------------------------------------------------------


def read_pins(permit: Permit, get=api_get) -> dict[str, dict]:
    """Endpoint listings, read once before calibration and then fixed (§3.4)."""
    path = permit.paths.base / "calib" / "endpoints.json"
    if path.is_file():
        return json.loads(path.read_text())
    out = {}
    for model in PINNED_MODELS:
        status, body = get(endpoints_path(model))
        pin = pin_endpoint(status, body, model)
        if pin is None:
            out[model] = {"endpoint_listing": [], "tag": None, "provider_name": None}
            continue
        entries = json.loads(body)["data"]["endpoints"]
        out[model] = {
            "endpoint_listing": [
                {"tag": e["tag"], "provider_name": e["provider_name"]} for e in entries
            ],
            "tag": pin[0],
            "provider_name": pin[1],
        }
    store.write_json(permit, path, out)
    return out


def observe(first: tuple | None, record: Mapping, provider: str | None) -> tuple:
    """(I_m, failed) after one more record. I_m is the first class-2 or class-3 pair; a
    wrong provider there, or any later mismatch, fails the model."""
    if record["class"] == "failure":
        return first, False
    pair = tuple(record["identity"])
    if first is None:
        return pair, pair[1] != provider
    return first, pair != first or record["class"] == "mismatch"


def identity_of(records: Mapping[str, dict], provider: str | None) -> tuple:
    """(I_m or None, failed) over records in call order."""
    first = None
    for record in records.values():
        first, failed = observe(first, record, provider)
        if failed:
            return first, True
    return first, False


# --- spend ---------------------------------------------------------------------------


def call_cost(model: str, record: Mapping) -> float:
    """The reported cost; without one, tokens at the plan's price; without those, the
    plan's assumed tokens (a timeout may still be billed)."""
    usage = record.get("usage") or {}
    if "cost" in usage:
        return float(usage["cost"])
    tokens = usage.get("input_tokens", ASSUMED_TOKENS[record["kind"]])
    return tokens * INPUT_USD_PER_TOKEN[model]


def projection(
    logs: Mapping[str, Mapping[str, dict]], planned: Mapping[str, Mapping[str, int]]
) -> tuple[float, float]:
    """(spent, projected total) over every model. `planned[model]` is calls by kind."""
    spent = total = 0.0
    for model, records in logs.items():
        for kind, calls in planned[model].items():
            costs = [call_cost(model, r) for r in records.values() if r["kind"] == kind]
            mean = (
                sum(costs) / len(costs)
                if costs
                else ASSUMED_TOKENS[kind] * INPUT_USD_PER_TOKEN[model]
            )
            spent += sum(costs)
            total += sum(costs) + mean * max(0, calls - len(costs))
    return spent, total


class Budget:
    """Shared by the four model threads."""

    def __init__(self, key: str, logs: Mapping[str, CallLog], planned: dict, get=api_get):
        self._key, self._get = key, get
        self.logs, self.planned = logs, planned
        self._lock = threading.Lock()

    def check(self) -> None:
        """Before each batch: the projection and `GET /api/v1/key` (§8.4, D-0027)."""
        with self._lock:
            records = {m: dict(log.records) for m, log in self.logs.items()}
            spent, total = projection(records, self.planned)
            if total > BUDGET_STOP_USD:
                raise Stop(f"the projected calibration cost exceeds ${BUDGET_STOP_USD}")
            require_budget(self._key, round(max(total - spent, 0.0), 4), self._get)


# --- the calls -----------------------------------------------------------------------


class ModelRun:
    """One model, one request at a time, in a fixed order, one attempt each."""

    def __init__(
        self,
        model: str,
        pin: Mapping,
        log: CallLog,
        caller,
        key: str,
        budget: Budget,
        stop: threading.Event,
        pause: Callable[[float], None] | None = None,
    ):
        self.model, self.tag, self.provider = model, pin["tag"], pin["provider_name"]
        self.log, self._caller, self._key = log, caller, key
        self._budget, self._stop = budget, stop
        self._pause = pause or stop.wait
        self._failures = self._made = 0
        self.identity, self._failed = identity_of(log.records, self.provider)

    def check_identity(self) -> None:
        if self._failed:
            raise Stop(f"{self.model} failed identity")

    def call(self, key: str, kind: str, body: dict, context: dict) -> None:
        if key in self.log.records:
            return
        if self._stop.is_set():
            raise Stop("stopped by another model's run")
        self.check_identity()
        if self._made % REPROJECT_EVERY == 0:
            self._budget.check()
        payload = json.dumps(body, allow_nan=False).encode()
        for attempt in range(5):
            outcome = self._caller.call(payload)
            if outcome.sent_at is not None:
                break
            self._pause(2.0**attempt)  # nothing was sent, so this is not an attempt
        else:
            raise Stop(f"{self.model}: cannot connect")
        result = classify(kind, outcome.status, outcome.body, self.identity, self._key)
        reason = outcome.failure if outcome.body is None else result.reason
        answer = result.answer or {} if result.kind == "match" else {}
        self.log.add(
            {
                "key": key,
                "kind": kind,
                **context,
                "tag": self.tag,
                "request_sha256": hashlib.sha256(payload).hexdigest(),
                "sent_at": outcome.sent_at.isoformat(),
                "latency_ms": outcome.latency_ms,
                "http_status": outcome.status,
                "class": result.kind,
                "reason": reason,
                "identity": None if result.identity is None else list(result.identity),
                "answer": answer or None,
                "usage": result.usage,
            }
        )
        self.identity, failed = observe(self.identity, self.log.records[key], self.provider)
        self._failed = self._failed or failed
        self._made += 1
        if self._made % REPROJECT_EVERY == 0:
            self._budget.check()
        self._failures = self._failures + 1 if result.kind == "failure" else 0
        if outcome.status in (402, 403):
            raise Stop(f"{self.model}: HTTP {outcome.status} (D-0008)")
        if self._failures >= MAX_CONSECUTIVE_FAILURES:
            raise Stop(f"{self.model}: {self._failures} failures in a row ({reason})")
        self.check_identity()

    def price(self, case: data.Case, variant: str, news: dict | None) -> None:
        body = price_request(self.model, self.tag, case.symbol, case.features, news)
        context = {"symbol": case.symbol, "features": body["state"]["features"] | (news or {})}
        self.call(price_key(case, variant), "price", body, context)

    def headline(self, pair: Pair) -> None:
        body = news_request(self.model, self.tag, pair.symbol, pair.headline)
        self.call(news_key(pair), "news", body, {"symbol": pair.symbol})

    def run(self, cases: Sequence[data.Case], pairs: Sequence[Pair]) -> None:
        # OPEN QUESTION (result.md): §3.4 lists "no-news, then with-news" before the
        # headline pairs, but a with-news request needs the judgments of those pairs. So:
        # no-news in case order, headlines in queue order, with-news in case order. The
        # first call, which sets I_m, is the same under any reading.
        for case in cases:
            self.price(case, "no_news", None)
        for pair in pairs:
            self.headline(pair)
        news = news_features(cases, pairs, self.log.records)
        with_news = [(c, n) for c, n in zip(cases, news, strict=True) if is_news_bar(n)]
        self._budget.planned[self.model]["price"] = len(cases) + len(with_news)
        for case, features in with_news:
            self.price(case, "news", features)
        self.check_identity()


def news_features(
    cases: Sequence[data.Case], pairs: Sequence[Pair], records: Mapping[str, dict]
) -> list[dict]:
    """§2.2 history: from this model's own judgments, with u = arrival + measured latency.
    A failed or invalid judgment gives nothing."""
    made: dict[date, list] = {}
    for pair in pairs:
        record = records.get(news_key(pair))
        if not record or record["class"] != "match" or not record["answer"]:
            continue
        if record["latency_ms"] > 1000:
            continue
        usable = pair.received_at + timedelta(milliseconds=record["latency_ms"])
        answer = record["answer"]
        made.setdefault(pair.received_at.date(), []).append(
            judgment(pair, usable, answer["noul"], answer["tone"])
        )
    return [plan_news_features(made.get(c.session, []), c.symbol, c.tau) for c in cases]


# --- scores and thresholds (§6.1) ----------------------------------------------------


def threshold_record(scores: Sequence[float]) -> dict:
    """The M0 form of one strategy's threshold."""
    if len(scores) < MIN_VALID:
        return {"not_tested": "calibration failed"}
    chosen = choose_threshold(scores, Q)
    if chosen is None:
        return {"not_tested": "degenerate scores"}
    if not math.isfinite(chosen.theta):
        raise ValueError("threshold is not finite")
    return {"theta": chosen.theta, "comparator": ">" if chosen.strict else ">="}


def status_of(threshold: Mapping) -> str:
    return threshold.get("not_tested", "ok")


def _score(records: Mapping[str, dict], key: str) -> float | None:
    record = records.get(key)
    if not record or record["class"] != "match" or not record["answer"]:
        return None
    return record["answer"]["score"]


def model_scores(
    cases: Sequence[data.Case], pairs: Sequence[Pair], records: Mapping[str, dict]
) -> tuple[list[float], list[float], int]:
    """(no-news scores, news-strategy scores, news-bar cases). Rule C7: on a news bar only
    the with-news answer counts; elsewhere the no-news answer."""
    no_news, with_news, bars = [], [], 0
    for case, features in zip(cases, news_features(cases, pairs, records), strict=True):
        plain = _score(records, price_key(case, "no_news"))
        if plain is not None:
            no_news.append(plain)
        if is_news_bar(features):
            bars += 1
            score = _score(records, price_key(case, "news"))
        else:
            score = plain
        if score is not None:
            with_news.append(score)
    return no_news, with_news, bars


def complete(
    cases: Sequence[data.Case], pairs: Sequence[Pair], records: Mapping[str, dict]
) -> bool:
    keys = [price_key(c, "no_news") for c in cases] + [news_key(p) for p in pairs]
    if not all(k in records for k in keys):
        return False
    return all(
        price_key(c, "news") in records
        for c, f in zip(cases, news_features(cases, pairs, records), strict=True)
        if is_news_bar(f)
    )


def b3_scores(cases: Sequence[data.Case]) -> list[float]:
    strategy = Momentum(None)
    scores = (
        strategy.score(
            SimpleNamespace(
                ret_15m_bps=c.features["ret_15m_bps"], vol_1m_bps=c.features["vol_1m_bps"]
            ),
            {},
        )
        for c in cases
    )
    return [s for s in scores if s is not None]


# --- B4 ------------------------------------------------------------------------------


def training_rows(paths, calendar: data.Calendar, history: data.History, symbols=data.SYMBOL_ORDER):
    """(features, symbols, labels, session index) of every labelled training case."""
    features, names, labels, where = [], [], [], []
    for n, session in enumerate(calendar.training):
        cases, quotes = data.build_cases(
            paths, session, history, list(session.eligible_bars()), symbols
        )
        for case in cases:
            later = quotes.get((case.symbol, case.i + data.LABEL_BARS))
            if later is None:  # no fresh quote at tau + 300 s: dropped
                continue
            features.append(case.features)
            names.append(case.symbol)
            labels.append(b4.label(case.quote.bid, case.quote.ask, later.bid, later.ask))
            where.append(n)
    return features, names, labels, where


def fit_b4(rows, sessions: int, cases: Sequence[data.Case], edges: str | None):
    """(M0 entry, fit document or None, public status)."""
    features, symbols, labels, where = rows
    public = {"training_sessions": sessions, "training_rows": len(labels)}
    try:
        if not labels:
            raise b4.NotComputable("there are no training rows")
        fitted = b4.fit(b4.design(features, symbols, edges), labels, where, sessions, edges)
    except b4.NotComputable as reason:
        return {"not_computable": str(reason)}, None, public | {"status": str(reason)}
    scores = fitted.score([c.features for c in cases], [c.symbol for c in cases])
    threshold = threshold_record([float(s) for s in scores])
    document = fitted.document()
    entry = {
        "C": fitted.c,
        "coefficients_sha256": b4.document_hash(document),
        "threshold": threshold,
    }
    public |= {
        "status": status_of(threshold),
        "C": fitted.c,
        "folds_used": fitted.folds_used,
        "convergence_warnings": fitted.convergence_warnings,
        "calibration_scores": len(scores),
    }
    return entry, document, public


# --- M0 (§6.2) -----------------------------------------------------------------------


def probe_lines(text: str) -> list[str]:
    """The three lines recorded in D-0023."""
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.startswith(("feed=iex ", "feed=sip ", "outcome: EXEC_FEED = "))
    ]
    if len(lines) != 3:
        raise GateError("D-0023 does not hold the three probe lines")
    return lines


def plan_commit(root: Path = ROOT) -> str:
    def git(*args):
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
        if done.returncode:
            raise GateError("cannot confirm the pre-registered plan with git")
        return done.stdout.strip()

    commit = git("log", "-1", "--format=%H", "--", PLAN)
    if not commit.startswith(PLAN_COMMIT):
        raise GateError(f"the plan's last change is not the pre-registered {PLAN_COMMIT}")
    if git("status", "--porcelain", "--", PLAN):
        raise GateError("the plan has uncommitted changes")
    return commit


def m0_body(
    commit: str,
    lines: list[str],
    pins: Mapping[str, Mapping],
    identities: Mapping[str, tuple | None],
    not_tested: Mapping[str, str | None],
    thresholds: dict,
    b4_entry: dict,
) -> dict:
    models = {}
    for model in PINNED_MODELS:
        identity = identities.get(model)
        models[model] = dict(pins[model]) | {
            "identity": None
            if identity is None
            else {"model": identity[0], "provider": identity[1]},
            "not_tested": not_tested.get(model),
        }
    return {
        "plan_commit": commit,
        "exec_feed": lines[-1].split("EXEC_FEED = ")[1].split()[0],
        "probe_lines": lines,
        "panel": list(PINNED_MODELS),
        "pin_rule": PIN_RULE,
        "models": models,
        "news_entitlement": "yes",  # D-0018, verified 2026-12-03 (task contract)
        "thresholds": thresholds,
        "b4_no_news": b4_entry,
    }


def _write_once(permit: Permit, path: Path, text: str) -> None:
    """Create `path` atomically; an existing file is never replaced."""
    permit.require_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(text)
    try:
        os.link(partial, path)
    except FileExistsError:
        raise GateError(f"{path.name} already exists; the manifest is append-only") from None
    finally:
        partial.unlink()


def write_m0(permit: Permit, body: dict) -> str:
    """Validate with the recorder's own gate, then write once. Returns the hash."""
    document = {"manifest": "M0", "sha256": manifest_hash(body), "body": body}
    text = json.dumps(document, indent=1, allow_nan=False)
    if redact.scrub(text) != text:
        raise GateError("M0 would contain a credential")
    with tempfile.TemporaryDirectory(dir=permit.paths.base) as scratch:
        (Path(scratch) / "manifest").mkdir()
        (Path(scratch) / "manifest" / "M0.json").write_text(text)
        load_m0(Path(scratch))
    _write_once(permit, permit.paths.base / "manifest" / "M0.json", text)
    return load_m0(permit.paths.root).sha256


def decision_failures(thresholds: Mapping[str, Mapping]) -> int:
    return sum(
        status_of(t) == "calibration failed" for name, t in thresholds.items() if name != "b3"
    )


def freeze(
    permit: Permit,
    pins: Mapping[str, Mapping],
    logs: Mapping[str, Mapping[str, dict]],
    cases: Sequence[data.Case],
    pairs: Sequence[Pair],
    rows,
    sessions: int,
    commit: str,
    lines: list[str],
    edges: str | None = None,
    accept: Sequence[str] = (),
) -> tuple[str, dict]:
    """Compute every M0 value and write M0. Returns (hash, public summary)."""
    edges = edges or b4.HALF_HOUR_EDGES
    if edges is None:
        raise b4.Undecided("the half-hour bin edges of plan §5.5 are not settled")
    identities, not_tested, thresholds, public = {}, {}, {}, {}
    for model in PINNED_MODELS:
        records = logs.get(model, {})
        pin = pins[model]
        summary = public[model] = call_summary(model, records)
        reason = None
        if pin["tag"] is None:
            reason = "no endpoint"
        else:
            identities[model], failed = identity_of(records, pin["provider_name"])
            if failed:
                if model not in accept:
                    raise Stop(f"{model} failed identity")
                reason = "identity"
            elif not complete(cases, pairs, records):
                raise Stop(f"{model}: calibration calls are not complete")
            elif identities[model] is None:
                raise Stop(f"{model}: no response established an identity")
        not_tested[model] = reason
        if reason:
            identities[model] = None
            for variant in ("no_news", "news"):
                thresholds[f"{model}|{variant}"] = {"not_tested": reason}
        else:
            no_news, with_news, bars = model_scores(cases, pairs, records)
            thresholds[f"{model}|no_news"] = threshold_record(no_news)
            thresholds[f"{model}|news"] = threshold_record(with_news)
            summary |= {
                "valid_no_news_scores": len(no_news),
                "valid_news_strategy_scores": len(with_news),
                "news_bar_cases": bars,
            }
        summary["status"] = {v: status_of(thresholds[f"{model}|{v}"]) for v in ("no_news", "news")}
    if decision_failures(thresholds) > 1 and "calibration-failed" not in accept:
        raise Stop("calibration failed for more than one decision strategy")
    b3 = b3_scores(cases)
    thresholds["b3"] = threshold_record(b3)
    b4_entry, document, b4_public = fit_b4(rows, sessions, cases, edges)
    if document is not None:
        path = permit.paths.base / "manifest" / "b4_no_news.json"
        text = json.dumps(document, allow_nan=False)
        if not path.exists():
            _write_once(permit, path, text)
        elif b4.document_hash(json.loads(path.read_text())) != b4.document_hash(document):
            raise GateError("a different B4 fit is already stored")
    body = m0_body(commit, lines, pins, identities, not_tested, thresholds, b4_entry)
    digest = write_m0(permit, body)
    summary = {
        "calibration_cases": len(cases),
        "headline_pairs": len(pairs),
        "models": public,
        "b3": {"scores": len(b3), "status": status_of(thresholds["b3"])},
        "b4_no_news": b4_public,
        "spend_usd": round(sum(p["cost_usd"] for p in public.values()), 4),
        "m0_sha256": digest,
    }
    return digest, summary


def call_summary(model: str, records: Mapping[str, dict]) -> dict:
    kinds = Counter(
        "headline" if r["kind"] == "news" else r["key"].rsplit("|", 1)[1] for r in records.values()
    )
    classes = Counter(r["class"] for r in records.values())
    problems = Counter(r["reason"] for r in records.values() if r["reason"])
    identities = Counter(
        " / ".join(r["identity"]) for r in records.values() if r["identity"] is not None
    )
    return {
        "calls": dict(kinds),
        "classes": dict(classes),
        "failures_and_invalid": dict(problems),
        "served_identities": dict(identities),
        "cost_usd": round(sum(call_cost(model, r) for r in records.values()), 6),
        "calls_without_reported_cost": sum(
            "cost" not in (r.get("usage") or {}) for r in records.values()
        ),
    }


# --- the command ---------------------------------------------------------------------


def load_calendar(source) -> data.Calendar:
    return data.split_calendar(source.calendar(data.CALENDAR_START, data.LAST_DAY))


def calibration_inputs(permit: Permit, calendar: data.Calendar, history: data.History):
    cases = []
    for session in calendar.calibration:
        found, _ = data.build_cases(permit.paths, session, history, data.calibration_bars(session))
        cases += found
    rows = data.load_news_rows(permit.paths, data.wanted_units(calendar))
    return cases, data.headline_pairs(rows, calendar.calibration)


def run_calls(
    permit: Permit, key: str, pins, cases, pairs, make_caller, accept=(), get=api_get
) -> None:
    """The four models side by side, each sequential. Any stop stops them all. A model in
    `accept` that has already failed identity is left alone."""
    tested = [m for m in PINNED_MODELS if pins[m]["tag"] is not None]
    logs = {m: CallLog(permit, m) for m in tested}
    for model in accept:
        if model in logs and identity_of(logs[model].records, pins[model]["provider_name"])[1]:
            tested.remove(model)
            del logs[model]
    news_bars = round(len(cases) * ASSUMED_NEWS_BAR_SHARE)
    planned = {m: {"price": len(cases) + news_bars, "news": len(pairs)} for m in tested}
    budget = Budget(key, logs, planned, get)
    stop = threading.Event()
    problems: list[str] = []

    def one(model: str) -> None:
        caller = make_caller()
        try:
            ModelRun(model, pins[model], logs[model], caller, key, budget, stop).run(cases, pairs)
            print(f"{model}: calls complete, {len(logs[model].records)} recorded")
        except (Stop, GateError) as reason:
            if str(reason) != "stopped by another model's run":
                problems.append(str(reason))
            stop.set()
        except BaseException as error:
            problems.append(f"{model}: {type(error).__name__}")
            stop.set()
        finally:
            caller.close()

    threads = [threading.Thread(target=one, args=(m,), daemon=True) for m in tested]
    for thread in threads:
        thread.start()
    try:
        while any(t.is_alive() for t in threads):
            for thread in threads:
                thread.join(300)
            if any(t.is_alive() for t in threads):
                done = {m: len(log.records) for m, log in logs.items()}
                spent, total = projection(
                    {m: dict(log.records) for m, log in logs.items()}, planned
                )
                print(f"calls so far: {done}; spent ${spent:.3f}, projected ${total:.3f}")
    finally:
        stop.set()
    if problems:
        raise Stop("; ".join(problems))


def parser() -> argparse.ArgumentParser:
    out = argparse.ArgumentParser(prog="calibrate", description=__doc__)
    out.add_argument(
        "step", nargs="?", default="all", choices=["all", "download", "calls", "freeze"]
    )
    out.add_argument("--data", type=Path, default=default_data(), help="data directory")
    out.add_argument("--workers", type=int, default=4, choices=range(1, 9))
    out.add_argument(
        "--accept",
        action="append",
        default=[],
        metavar="MODEL|calibration-failed",
        help="after reporting a stop: record this model as not tested (identity), or write "
        "M0 although more than one decision strategy failed calibration",
    )
    return out


def run(args) -> int:
    permit = authorize(args.data, smoke=False)  # refuses window dates until M0 exists
    manifest = permit.paths.base / "manifest" / "M0.json"
    if os.path.lexists(manifest):
        print(f"M0 already exists, sha256 {load_m0(permit.paths.root).sha256}; nothing to do")
        return 0
    commit = plan_commit()
    lines = probe_lines((ROOT / "docs/decisions/D-0023-execution-feed-rule.md").read_text())
    source = AlpacaData()
    calendar = load_calendar(source)
    if args.step in ("all", "download"):
        counts = data.download_all(calendar, AlpacaData, permit, args.workers)
        if any(c["failed"] for c in counts.values()):
            print("some downloads failed; run again to resume")
            return 1
        if args.step == "download":
            return 0
    history = data.History(permit.paths, calendar)
    cases, pairs = calibration_inputs(permit, calendar, history)
    print(f"calibration: {len(cases)} decidable cases, {len(pairs)} headline pairs")
    pins = read_pins(permit)
    if args.step in ("all", "calls"):
        key = openrouter_key()
        clock = SteadyClock()
        run_calls(
            permit, key, pins, cases, pairs, lambda: PersistentCaller(key, clock), args.accept
        )
        if args.step == "calls":
            return 0
    logs = {m: CallLog(permit, m).records for m in PINNED_MODELS}
    rows = training_rows(permit.paths, calendar, history)
    digest, summary = freeze(
        permit, pins, logs, cases, pairs, rows, len(calendar.training), commit, lines,
        accept=args.accept,
    )  # fmt: skip
    store.write_json(permit, permit.paths.base / "calib" / "summary.json", summary)
    print(json.dumps(summary, indent=1))
    print(f"M0 sha256 {digest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    args.data = args.data.expanduser()
    sys.stdout.reconfigure(line_buffering=True)
    with redact.guard():  # everything printed or logged from here is scrubbed
        logging.basicConfig(level=logging.WARNING, force=True, stream=sys.stderr)
        try:
            return run(args)
        except (GateError, DownloadError, Stop, b4.Undecided) as refusal:
            print(f"calibrate: stopped: {refusal}", file=sys.stderr)
            return 2
        finally:
            logging.basicConfig(force=True, stream=sys.__stderr__)


if __name__ == "__main__":
    raise SystemExit(main())
