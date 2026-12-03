"""One shadow session (edge-test plan §1.6-1.7, §2, §4.1 steps 1 and 6). NO ORDERS.

`SessionRunner` holds the state and has no threads, sockets or sleeps: data, connection
events, call results and snapshot times are handed to it, each with its receipt time.
`shadow.py` drives it. There is no broker here, and nothing that could place an order.

Everything a snapshot uses is filtered here by receipt time (plan §0, receipt rule).
Only `news_job` is called from other threads.
"""

import hashlib
import itertools
import json
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from tradebot import store
from tradebot.alpaca_data import Session
from tradebot.clock import Clock
from tradebot.decision import PINNED_MODELS, CallOutcome, Classified, classify, eligible
from tradebot.features import SnapshotQuote, snapshot_case, valid_quote
from tradebot.gate import GateError, ModelPin
from tradebot.market import Bar
from tradebot.news import (
    SYMBOLS,
    Coverage,
    PairQueue,
    UsableJudgment,
    is_news_bar,
    judgment,
    plan_news_features,
)
from tradebot.question import news_request, price_request
from tradebot.shadowlog import ShadowLog

MINUTE_NS = 60_000_000_000
# How far back from tau a quote's receipt is searched. A fresh quote is stamped within
# 5 s of tau, so this leaves 10 s for the bot clock running behind the exchange's.
QUOTE_SEARCH_NS = 15_000_000_000
QUOTE_KEEP_NS = 120_000_000_000


@dataclass(frozen=True)
class Job:
    seq: int  # dispatch order
    kind: str  # price | news
    model: str
    symbol: str
    tag: str
    body: bytes
    i: int | None = None
    variant: str | None = None  # no_news | news
    kappa: datetime | None = None
    sigma: datetime | None = None
    features: dict | None = None
    pair: object | None = None

    @property
    def request_hash(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


class ModelStatus:
    """`active`, `frozen` (from Phi) or `not_tested`, kept across sessions (plan §4.1)."""

    def __init__(self, path: Path, m0_sha256: str, models: Mapping[str, ModelPin]):
        self._path = path
        if path.exists():
            self.state = json.loads(path.read_text())
            if self.state["m0"] != m0_sha256:
                raise GateError(f"{path} was written under a different M0")
        else:
            self.state = {"m0": m0_sha256, "first_snapshot": None, "models": {}}
            for model, pin in models.items():
                self.state["models"][model] = {
                    "status": "not_tested" if pin.not_tested else "active",
                    "reason": pin.not_tested,
                    "phi": None,
                    "deferred_after": None,
                }
            self._save()

    def _save(self) -> None:
        store.write_json(self._path, self.state)

    def of(self, model: str) -> str:
        return self.state["models"][model]["status"]

    def first_snapshot(self, at: datetime) -> None:
        if self.state["first_snapshot"] is None:
            self.state["first_snapshot"] = at.isoformat()
            self._save()

    def mismatch(self, model: str, received: datetime, is_eligible: bool) -> str | None:
        """The identity side effect of one mismatch. Returns what happened, if anything."""
        entry = self.state["models"][model]
        if entry["status"] != "active":
            return None
        if self.state["first_snapshot"] is None:
            entry.update(status="not_tested", reason="identity changed before the window")
            entry["deferred_after"] = None
            what = "not_tested"
        elif is_eligible:
            entry.update(status="frozen", phi=received.isoformat(), reason="identity_mismatch")
            entry["deferred_after"] = None
            what = "frozen"
        else:
            waiting = entry["deferred_after"]
            if waiting and datetime.fromisoformat(waiting) <= received:
                return None
            entry["deferred_after"] = received.isoformat()
            what = "freeze_deferred"
        self._save()
        return what

    def apply_deferred(self, kappa: datetime) -> list[str]:
        """Step 1 of a snapshot time: deferred freezes scheduled strictly before it."""
        frozen = []
        for model, entry in self.state["models"].items():
            after = entry["deferred_after"]
            if after and datetime.fromisoformat(after) < kappa and entry["status"] == "active":
                entry.update(status="frozen", phi=kappa.isoformat(), reason="identity_mismatch")
                entry["deferred_after"] = None
                frozen.append(model)
        if frozen:
            self._save()
        return frozen


class SessionRunner:
    def __init__(
        self,
        session: Session,
        pins: Mapping[str, ModelPin],
        news_entitlement: bool,
        status: ModelStatus,
        log: ShadowLog,
        recorder: store.Recorder,
        earlier: Mapping[str, Sequence[Mapping[int, float]]],
        clock: Clock,
        run_id: str,
        symbols: Sequence[str] = SYMBOLS,
        seen_pairs: Mapping[str, Sequence[tuple]] | None = None,
        identities: Mapping[str, tuple[str, str]] | None = None,
        key: str = "",
    ):
        """`identities` is only for smoke runs without M0, where I_m is the first
        response. `key` is used solely to refuse storing a served name that echoes it."""
        self.session = session
        self.symbols = tuple(sorted(symbols))
        self.news_enabled = news_entitlement
        self.status = status
        self.coverage = Coverage()
        self.counts: Counter = Counter()
        self.cost_usd = 0.0
        self.identities = {m: p.identity for m, p in pins.items()} | dict(identities or {})
        self._pins = pins
        self._log = log
        self._recorder = recorder
        self._earlier = earlier
        self._clock = clock
        self._run_id = run_id
        self._key = key
        self._seq = itertools.count()
        self._open_ns = store.to_ns(session.open)
        self._bars: dict[str, dict[int, tuple[Bar, datetime]]] = {s: {} for s in self.symbols}
        self._quotes: dict[str, deque] = {s: deque() for s in self.symbols}
        self._queues = {m: PairQueue((seen_pairs or {}).get(m, ())) for m in PINNED_MODELS}
        self._judgments: dict[str, list[UsableJudgment]] = {m: [] for m in PINNED_MODELS}
        self._cases: dict[int, dict] = {}
        self._answers: dict[tuple, tuple] = {}
        self._closed = False

    # --- data and connections ---------------------------------------------------------

    def on_bar(self, symbol: str, t_ns: int, values: tuple, received: datetime) -> None:
        """`values` is (open, high, low, close, volume, vwap)."""
        if symbol not in self._bars:
            return
        row = (symbol, t_ns, *values, t_ns, store.to_ns(received))
        self._recorder.add("bars", row)
        i, rest = divmod(t_ns - self._open_ns, MINUTE_NS)
        if rest == 0 and 0 <= i < self.session.bars:
            bar = Bar(symbol, self.session.tau(i) - timedelta(minutes=1), *values)
            self._bars[symbol].setdefault(i, (bar, received))

    def on_quote(
        self,
        symbol: str,
        t_ns: int,
        bid: float,
        ask: float,
        sizes: tuple[float, float],
        received: datetime,
    ) -> None:
        if symbol not in self._quotes:
            return
        n = self.counts["quotes"] = self.counts["quotes"] + 1
        received_ns = store.to_ns(received)
        row = (symbol, t_ns, bid, ask, t_ns, n, *sizes, received_ns)
        self._recorder.add("quotes", row)
        if valid_quote(bid, ask):
            quotes = self._quotes[symbol]
            quotes.append((t_ns, received_ns, bid, ask))
            while quotes[0][1] < received_ns - QUOTE_KEEP_NS:
                quotes.popleft()

    def on_news(
        self,
        article_id: str,
        symbols: Sequence[str],
        headline: str,
        summary: str,
        created_ns: int,
        updated_ns: int,
        received: datetime,
    ) -> None:
        for symbol in sorted(set(symbols) & set(self.symbols)):
            self._recorder.add(
                "news",
                (
                    article_id,
                    symbol,
                    created_ns,
                    updated_ns,
                    headline,
                    summary,
                    store.to_ns(received),
                ),
            )
        if not (self.news_enabled and self.coverage.connected) or self._closed:
            return
        if received >= self.session.close:
            return
        wanted = set(symbols) & set(self.symbols)
        added = [
            len(queue.add(article_id, wanted, headline, received))
            for queue in self._queues.values()
        ]
        self.counts["news_pairs"] += max(added)

    def on_news_connection(self, connected: bool, at: datetime) -> None:
        """Connected from the subscription acknowledgement until close or error."""
        if connected == self.coverage.connected:
            return
        (self.coverage.acknowledged if connected else self.coverage.lost)(at)
        self.event("news_connected" if connected else "news_disconnected", "", at)

    def event(self, name: str, detail: str = "", at: datetime | None = None) -> None:
        self.counts[f"event:{name}"] += 1
        self._log.add(
            "events",
            {
                "run_id": self._run_id,
                "session": self.session.day.isoformat(),
                "at": at or self._clock.now(),
                "event": name,
                "detail": detail,
            },
        )

    # --- snapshot (step 6) ------------------------------------------------------------

    def _snapshot_quote(self, symbol: str, tau_ns: int, kappa_ns: int) -> SnapshotQuote | None:
        """The last valid quote with t <= tau among those received by kappa (§1.7)."""
        best = None
        for t_ns, received_ns, bid, ask in reversed(self._quotes[symbol]):
            if received_ns < tau_ns - QUOTE_SEARCH_NS:
                break
            if received_ns <= kappa_ns and t_ns <= tau_ns and (best is None or t_ns > best.t_ns):
                best = SnapshotQuote(t_ns, received_ns, bid, ask)
        return best

    def snapshot(self, i: int) -> list[Job]:
        """Write the snapshot records of bar `i` and return the price calls to dispatch."""
        session = self.session
        tau, kappa, sigma = session.tau(i), session.kappa(i), session.sigma(i)
        for model in self.status.apply_deferred(kappa):
            self.event("model_frozen", model, kappa)
        written = self._clock.now()
        if written >= sigma:  # too late to be a record "at kappa": an outage
            self.event("snapshot_missed", str(i), written)
            return []
        tau_ns, kappa_ns = store.to_ns(tau), store.to_ns(kappa)
        covered = self.coverage.covers(tau, session.news_connect) if self.news_enabled else None
        records, cases = [], {}
        for symbol in self.symbols:
            bars = {
                j: bar
                for j, (bar, received) in self._bars[symbol].items()
                if j <= i and received <= kappa
            }
            quote = self._snapshot_quote(symbol, tau_ns, kappa_ns)
            features, reasons = snapshot_case(bars, quote, i, tau_ns, self._earlier.get(symbol, ()))
            decidable = features is not None
            news = {m: plan_news_features(self._judgments[m], symbol, tau) for m in PINNED_MODELS}
            cases[symbol] = {
                "features": features,
                "news": news,
                "dispatched": {m: self.status.of(m) == "active" for m in PINNED_MODELS},
            }
            support = decidable and (covered is not False)
            self.counts["cases"] += 1
            self.counts["decidable"] += decidable
            self.counts["support"] += support
            received_bar = self._bars[symbol].get(i)
            records.append(
                {
                    "run_id": self._run_id,
                    "session": session.day.isoformat(),
                    "symbol": symbol,
                    "i": i,
                    "tau": tau,
                    "kappa": kappa,
                    "written_at": written,
                    "decidable": decidable,
                    "reasons": ",".join(reasons),
                    "news_covered": covered,
                    "support": support,
                    "features": features,
                    "quote_t_ns": quote.t_ns if quote else None,
                    "quote_received_at": _from_ns(quote.received_ns, tau) if quote else None,
                    "bid": quote.bid if quote else None,
                    "ask": quote.ask if quote else None,
                    "bar_received_at": received_bar[1] if received_bar else None,
                }
            )
        self._log.add("snapshots", *records)
        self.status.first_snapshot(kappa)
        self._cases[i] = cases
        return self._price_jobs(i, cases, kappa, sigma)

    def _price_jobs(self, i: int, cases: dict, kappa: datetime, sigma: datetime) -> list[Job]:
        """Panel order, then symbol, then no-news before with-news (step 6)."""
        jobs = []
        for model in PINNED_MODELS:
            if self.status.of(model) != "active":
                continue
            tag = self._pins[model].tag
            for symbol in self.symbols:
                case = cases[symbol]
                if case["features"] is None:
                    continue
                news = case["news"][model]
                variants = [("no_news", None)]
                if self.news_enabled and is_news_bar(news):
                    variants.append(("news", news))
                for variant, extra in variants:
                    body = price_request(model, tag, symbol, case["features"], extra)
                    jobs.append(
                        Job(
                            next(self._seq),
                            "price",
                            model,
                            symbol,
                            tag,
                            _encode(body),
                            i=i,
                            variant=variant,
                            kappa=kappa,
                            sigma=sigma,
                            features=body["state"]["features"] | (extra or {}),
                        )
                    )
        return jobs

    # --- news worker ------------------------------------------------------------------

    def news_job(self, model: str, now: datetime) -> tuple[Job | None, list]:
        """The next headline call for `model`, and any pairs dropped as too old."""
        if self._closed or now >= self.session.close or self.status.of(model) != "active":
            return None, []
        pair, dropped = self._queues[model].pop(now)
        if pair is None:
            return None, dropped
        tag = self._pins[model].tag
        body = _encode(news_request(model, tag, pair.symbol, pair.headline))
        job = Job(next(self._seq), "news", model, pair.symbol, tag, body, pair=pair)
        return job, dropped

    # --- results (step 1) -------------------------------------------------------------

    def on_result(self, job: Job, outcome: CallOutcome) -> None:
        model = job.model
        is_eligible, why_not = eligible(
            job.kappa, job.sigma, outcome.sent_at, outcome.received_at, outcome.latency_ms
        )
        if outcome.body is None:
            result = Classified("failure", outcome.failure)
            is_eligible = False
        else:
            result = classify(
                job.kind, outcome.status, outcome.body, self.identities.get(model), self._key
            )
            if self.identities.get(model) is None and result.kind == "match":
                self.identities[model] = result.identity  # smoke only: first response
        cost = result.usage.get("cost")
        self.cost_usd += cost or 0
        if result.kind == "mismatch":
            what = self.status.mismatch(model, outcome.received_at, is_eligible)
            if what:
                self.event(f"model_{what}", model, outcome.received_at)

        if outcome.body is None:
            reason = outcome.failure
        elif not is_eligible:
            reason = why_not
        elif result.kind != "match" or result.answer is None:
            reason = result.reason
        elif self.status.of(model) != "active":
            reason = f"model_{self.status.of(model)}"
        else:
            reason = None
        decided = reason is None
        answer = result.answer or {}
        score = answer.get("score") if decided and job.kind == "price" else None

        if job.kind == "price":
            self._answers[(job.i, model, job.symbol, job.variant)] = (score, reason, job.seq)
        elif decided and outcome.received_at < self.session.close:
            self._add_judgment(job, outcome, answer)
        self.counts[f"{job.kind}:{result.kind}"] += 1
        self.counts[f"{job.kind}:{reason or 'used'}"] += 1
        self._log.add(
            "calls",
            {
                "run_id": self._run_id,
                "session": self.session.day.isoformat(),
                "seq": job.seq,
                "kind": job.kind,
                "model": model,
                "symbol": job.symbol,
                "i": job.i,
                "variant": job.variant,
                "article_id": None if job.pair is None else str(job.pair.article_id),
                "tag": job.tag,
                "request_hash": job.request_hash,
                "features": job.features,
                "sent_at": outcome.sent_at,
                "received_at": outcome.received_at,
                "latency_ms": outcome.latency_ms,
                "http_status": outcome.status,
                "class": result.kind,
                "reason": reason,
                "eligible": is_eligible,
                "served_model": result.served_model,
                "provider": result.provider,
                "probabilities": answer.get("probabilities") or answer.get("tone"),
                "score": answer.get("score"),
                "noul": answer.get("noul"),
                "usage": result.usage,
                "outcome": ("score" if job.kind == "price" else "judgment") if decided else "none",
            },
        )

    def _add_judgment(self, job: Job, outcome: CallOutcome, answer: dict) -> None:
        made = judgment(job.pair, outcome.received_at, answer["noul"], answer["tone"])
        self._judgments[job.model].append(made)
        self._log.add(
            "judgments",
            {
                "run_id": self._run_id,
                "session": self.session.day.isoformat(),
                "model": job.model,
                "article_id": str(made.article_id),
                "symbol": made.symbol,
                "received_at": made.received_at,
                "usable_at": made.usable_at,
                "material": made.material,
                "tone": made.tone,
            },
        )

    def pair_dropped(self, model: str, pairs: Sequence) -> None:
        for pair in pairs:
            self.event("news_pair_dropped", f"{model} {pair.article_id} {pair.symbol}")

    # --- after sigma, and the close ---------------------------------------------------

    def finalize(self, i: int) -> None:
        """One decision row per case, model and variant, including every failure."""
        cases = self._cases.pop(i, None)
        if cases is None:
            return
        rows = []
        for symbol, case in cases.items():
            for model in PINNED_MODELS:
                news_bar = self.news_enabled and is_news_bar(case["news"][model])
                for variant in ("no_news", "news"):
                    source = "news" if variant == "news" and news_bar else "no_news"
                    seq = None
                    if variant == "news" and not self.news_enabled:
                        score, reason = None, "no_news_entitlement"
                    elif self.status.of(model) == "not_tested":
                        score, reason = None, "model_not_tested"
                    elif case["features"] is None:
                        score, reason = None, "not_decidable"
                    elif not case["dispatched"][model]:
                        score, reason = None, "model_frozen"
                    else:
                        score, reason, seq = self._answers.get(
                            (i, model, symbol, source), (None, "no_answer", None)
                        )
                    rows.append(
                        {
                            "run_id": self._run_id,
                            "session": self.session.day.isoformat(),
                            "symbol": symbol,
                            "i": i,
                            "model": model,
                            "variant": variant,
                            "score": score,
                            "reason": reason or "score",
                            "from_no_news": variant == "news" and source == "no_news",
                            "news_bar": news_bar,
                            "call_seq": seq,
                        }
                    )
        self._log.add("decisions", *rows)
        self._answers = {k: v for k, v in self._answers.items() if k[0] != i}

    def close(self) -> None:
        """At the session close the news queues are cleared (plan §2.1)."""
        if not self._closed:
            self._closed = True
            for model, queue in self._queues.items():
                cleared = queue.clear()
                if cleared:
                    self.event("news_queue_cleared", f"{model} {cleared}")


def _encode(body: dict) -> bytes:
    return json.dumps(body, allow_nan=False).encode()


def _from_ns(ns: int, like: datetime) -> datetime:
    return like + timedelta(microseconds=(ns - store.to_ns(like)) // 1000)
