"""One shadow session (edge-test plan §1.6-1.7, §2, §4.1 steps 1 and 6). NO ORDERS.

`SessionRunner` holds the state and has no threads, sockets or sleeps: data, connection
events, call results and snapshot times are handed to it, each with its receipt time.
`shadow.py` drives it. There is no broker here, and nothing that could place an order.

Everything a snapshot uses is filtered here by receipt time (plan §0, receipt rule).
Only `news_job` is called from other threads.
"""

import contextlib
import hashlib
import itertools
import json
import threading
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from tradebot import redact, store
from tradebot.alpaca_data import Session, next_scheduled_kappa
from tradebot.clock import Clock
from tradebot.decision import (
    PINNED_MODELS,
    CallOutcome,
    Classified,
    against,
    classify,
    error_class,
)
from tradebot.features import SnapshotQuote, snapshot_case, valid_quote
from tradebot.gate import GateError, ModelPin, Permit
from tradebot.market import Bar
from tradebot.news import (
    PAIR_TTL,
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
from tradebot.simulator import SEND_LIMIT, ineligibility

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
    """`active`, `frozen` (from Phi) or `not_tested`, kept across sessions (plan §4.1).

    A deferred freeze is stored as the time it takes effect, fixed from the calendar when
    the response is received (C3); it does not depend on the bot running then."""

    def __init__(self, permit: Permit, m0_sha256: str, models: Mapping[str, ModelPin]):
        self._permit = permit
        self._path = permit.paths.shadow / "model_status.json"
        if self._path.exists():
            self.state = json.loads(self._path.read_text())
            if self.state["m0"] != m0_sha256:
                raise GateError(f"{self._path} was written under a different M0")
        else:
            self.state = {"m0": m0_sha256, "first_snapshot": None, "models": {}}
            for model, pin in models.items():
                self.state["models"][model] = {
                    "status": "not_tested" if pin.not_tested else "active",
                    "reason": pin.not_tested,
                    "phi": None,
                    "deferred_to": None,
                }
            self._save()

    def _save(self) -> None:
        store.write_json(self._permit, self._path, self.state)

    def of(self, model: str, at: datetime | None = None) -> str:
        """The status, counting a deferred freeze due by `at`. Reads only."""
        entry = self.state["models"][model]
        due = entry["deferred_to"]
        if entry["status"] == "active" and due and at and datetime.fromisoformat(due) <= at:
            return "frozen"
        return entry["status"]

    def first_snapshot(self, at: datetime) -> None:
        if self.state["first_snapshot"] is None:
            self.state["first_snapshot"] = at.isoformat()
            self._save()

    def settle(self, at: datetime) -> list[str]:
        """Apply every deferred freeze due by `at` (step 1, before anything else at `at`)."""
        frozen = []
        for model, entry in self.state["models"].items():
            if entry["status"] == "active" and self.of(model, at) == "frozen":
                entry.update(status="frozen", phi=entry["deferred_to"])
                entry.update(reason="identity_mismatch", deferred_to=None)
                frozen.append(model)
        if frozen:
            self._save()
        return frozen

    def mismatch(
        self, model: str, received: datetime, is_eligible: bool, next_kappa: datetime | None
    ) -> str | None:
        """The identity side effect of one mismatch, after `settle(received)`."""
        entry = self.state["models"][model]
        if entry["status"] != "active":
            return None
        first = self.state["first_snapshot"]
        if first is None or received < datetime.fromisoformat(first):
            entry.update(status="not_tested", reason="identity changed before the window")
            entry["deferred_to"] = None
            what = "not_tested"
        elif is_eligible or next_kappa is None:  # no later kappa known: freeze at once
            entry.update(status="frozen", phi=received.isoformat(), reason="identity_mismatch")
            entry["deferred_to"] = None
            what = "frozen"
        else:
            waiting = entry["deferred_to"]
            if waiting and datetime.fromisoformat(waiting) <= next_kappa:
                return None
            entry["deferred_to"] = next_kappa.isoformat()
            what = "freeze_deferred"
        self._save()
        return what


class SessionRunner:
    def __init__(
        self,
        permit: Permit,
        session: Session,
        status: ModelStatus,
        log: ShadowLog,
        recorder: store.Recorder,
        earlier: Mapping[str, Sequence[Mapping[int, float]]],
        clock: Clock,
        run_id: str,
        calendar: Sequence[Session],
        symbols: Sequence[str] = SYMBOLS,
        seen_pairs: Mapping[str, Sequence[tuple]] | None = None,
        smoke_pins: Mapping[str, ModelPin] | None = None,
        key: str = "",
    ):
        """Pins, identities and news entitlement come from the permit's M0. Only a smoke
        run, which is pre-window by the same permit, may pass pins of its own (and then
        I_m is the first response). `key` only keeps an echoed key out of served names."""
        permit.require_snapshot(session.day)
        if permit.smoke:
            pins, entitled = dict(smoke_pins or {}), True
        else:
            m0 = permit.require_m0()
            if smoke_pins is not None:
                raise GateError("an evaluation run takes its pins from M0 only")
            pins, entitled = m0.models, m0.news_entitlement
        self.session = session
        self.symbols = tuple(sorted(symbols))
        self.news_enabled = entitled
        self.status = status
        self.coverage = Coverage()
        self.counts: Counter = Counter()
        self.cost_usd = 0.0
        self.identities = {m: p.identity for m, p in pins.items()}
        self._pins = pins
        self._calendar = list(calendar)
        self._log = log
        self._recorder = recorder
        self._earlier = earlier
        self._clock = clock
        self._run_id = run_id
        self._key = key
        self._seq = itertools.count()
        self._open_ns = store.to_ns(session.open)
        self._bars: dict[str, dict[int, tuple]] = {s: {} for s in self.symbols}
        self._quotes: dict[str, deque] = {s: deque() for s in self.symbols}
        self._queues = {m: PairQueue((seen_pairs or {}).get(m, ())) for m in PINNED_MODELS}
        self._judgments: dict[str, list[UsableJudgment]] = {m: [] for m in PINNED_MODELS}
        self._cases: dict[int, dict] = {}  # cases whose snapshot was computed at kappa
        self._commits: dict[int, datetime] = {}  # bar -> stamp of the record's commit return
        self._commit_lock = threading.Lock()
        self._writers: list[threading.Thread] = []
        self._noted: set[int] = set()
        self._dispatched: set[int] = set()  # seq of price calls dispatched by step 6
        self._answers: dict[tuple, tuple] = {}
        # Held by a news send from its check to its write, and by any change of status.
        self._send_locks = {m: threading.Lock() for m in PINNED_MODELS}
        self._closed = False
        self._retired: set[str] = set()

    # --- data and connections ---------------------------------------------------------

    def on_bar(self, symbol: str, t_ns: int, values: tuple, received: datetime) -> None:
        """`values` is (open, high, low, close, volume, vwap), exact Decimals."""
        if symbol not in self._bars:
            return
        row = (symbol, t_ns, *values, t_ns, store.to_ns(received))
        self._recorder.add("bars", row)
        i, rest = divmod(t_ns - self._open_ns, MINUTE_NS)
        if rest == 0 and 0 <= i < self.session.bars:
            self._bars[symbol].setdefault(i, (values, received))  # first version (C8.4)

    def on_quote(
        self,
        symbol: str,
        t_ns: int,
        bid: Decimal,
        ask: Decimal,
        sizes: tuple[Decimal, Decimal],
        received: datetime,
    ) -> None:
        if symbol not in self._quotes:
            return
        n = self.counts["quotes"] = self.counts["quotes"] + 1
        received_ns = store.to_ns(received)
        valid = valid_quote(bid, ask)
        row = (symbol, t_ns, bid, ask, t_ns, n, *sizes, valid, received_ns)
        self._recorder.add("quotes", row)
        if valid:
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
        # Feed text is untrusted and could echo a credential: removed before it goes anywhere.
        article_id, headline, summary = map(redact.scrub, (article_id, headline, summary))
        wanted = set(symbols) & set(self.symbols)
        for symbol in sorted(wanted):
            row = (article_id, symbol, created_ns, updated_ns, headline, summary)
            self._recorder.add("news", (*row, store.to_ns(received)))
        if not (self.news_enabled and self.coverage.connected) or self._closed:
            return
        if received >= self.session.close:
            return
        added = [
            len(self._queues[model].add(article_id, wanted, headline, received))
            for model in PINNED_MODELS
            if self.status.of(model, received) == "active"  # C8.6
        ]
        self.counts["news_pairs"] += max(added, default=0)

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

    # --- freezes ------------------------------------------------------------------------

    @contextlib.contextmanager
    def _status_change(self):
        for model in PINNED_MODELS:
            self._send_locks[model].acquire()
        try:
            yield
        finally:
            for model in PINNED_MODELS:
                self._send_locks[model].release()

    def send_lock(self, job: Job):
        return self._send_locks[job.model] if job.kind == "news" else None

    def settle(self, at: datetime) -> None:
        """Deferred freezes due by `at`, and drop what a stopped model still has queued."""
        with self._status_change():
            frozen = self.status.settle(at)
        for model in frozen:
            self.event("model_frozen", model, at)
        for model in PINNED_MODELS:
            if model not in self._retired and self.status.of(model) != "active":
                self._retired.add(model)
                cleared = self._queues[model].clear()  # C8.6
                if cleared:
                    self.event("news_pairs_dropped_for_model", f"{model} {cleared}", at)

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

    def _feature_bars(self, symbol: str, i: int, kappa: datetime) -> dict[int, Bar]:
        """Bars received by kappa, as float64 for the feature arithmetic only (C5)."""
        out = {}
        for j, (values, received) in self._bars[symbol].items():
            if j <= i and received <= kappa:
                start = self.session.tau(j) - timedelta(minutes=1)
                out[j] = Bar(symbol, start, *map(float, values))
        return out

    def snapshot(self, i: int) -> list[Job]:
        """Compute the snapshot of bar `i`, decide support, start writing the record and
        return the price calls, without waiting for the write (plan v1.1 step 6, C8.5)."""
        session = self.session
        day = session.day.isoformat()
        tau, kappa, sigma = session.tau(i), session.kappa(i), session.sigma(i)
        self.settle(kappa)
        now = self._clock.now()
        if now < kappa or now >= sigma:
            self.event("snapshot_missed", str(i), now)
            return []
        tau_ns, kappa_ns = store.to_ns(tau), store.to_ns(kappa)
        covered = self.coverage.covers(tau, session.news_connect) if self.news_enabled else None
        records, cases = [], {}
        for symbol in self.symbols:
            bars = self._feature_bars(symbol, i, kappa)
            quote = self._snapshot_quote(symbol, tau_ns, kappa_ns)
            features, reasons = snapshot_case(bars, quote, i, tau_ns, self._earlier.get(symbol, ()))
            decidable = features is not None
            news = {m: plan_news_features(self._judgments[m], symbol, tau) for m in PINNED_MODELS}
            cases[symbol] = {
                "features": features,
                "news": news,
                "dispatched": {m: self.status.of(m) == "active" for m in PINNED_MODELS},
            }
            received_bar = self._bars[symbol].get(i)
            if received_bar and received_bar[1] > kappa:
                received_bar = None
            records.append(
                {
                    "run_id": self._run_id,
                    "session": day,
                    "symbol": symbol,
                    "i": i,
                    "tau": tau,
                    "kappa": kappa,
                    "decidable": decidable,
                    "reasons": ",".join(reasons),
                    "news_covered": covered,
                    "support": decidable and covered is not False,
                    "features": features,
                    "quote_t_ns": quote.t_ns if quote else None,
                    "quote_received_at": _from_ns(quote.received_ns, tau) if quote else None,
                    "bid": quote.bid if quote else None,
                    "ask": quote.ask if quote else None,
                    "bar_received_at": received_bar[1] if received_bar else None,
                }
            )
        self.status.first_snapshot(kappa)
        for record in records:
            self.counts["cases"] += 1
            self.counts["decidable"] += record["decidable"]
            self.counts["support_at_kappa"] += record["support"]  # before outages
        self._cases[i] = cases
        jobs = self._price_jobs(i, cases, kappa, sigma)
        self._dispatched.update(job.seq for job in jobs)
        self._start_commit(i, records)
        return jobs

    # --- the record's commit and the outage condition (C8.5) --------------------------

    def _start_commit(self, i: int, records: list[dict]) -> None:
        log = self._log.cursor()
        entry = {"run_id": self._run_id, "session": self.session.day.isoformat(), "i": i}

        def write() -> None:
            try:
                log.add("snapshots", *records)  # returns when the commit has returned
                with self._commit_lock:  # stamp and in-process record together
                    stamp = self._commits[i] = self._clock.now()
                # The completion entry only records the stamp; it may land after sigma.
                log.add("snapshot_commits", entry | {"committed_at": stamp})
            except Exception as error:  # no stamp or no entry: an outage, not a crash
                self.counts[f"internal_error:snapshot_write:{error_class(error)}"] += 1

        writer = threading.Thread(target=write, daemon=True)
        self._writers.append(writer)
        writer.start()

    def note_outage_at_sigma(self, i: int) -> bool | None:
        """The bot's own view at sigma, LOGGED ONLY. Every evaluation decides outages from
        the sealed completion log (`afterclose.case_status`), never from this."""
        if i not in self._cases:
            return None
        if i not in self._noted:
            self._noted.add(i)
            with self._commit_lock:
                stamp = self._commits.get(i)
            late = stamp is None or stamp >= self.session.sigma(i)
            if late:
                self.event("snapshot_commit_not_seen_by_sigma", str(i))
            return late
        return None

    def join_commits(self, timeout_s: float = 10) -> None:
        for writer in self._writers:
            writer.join(timeout_s)
        self._writers = [w for w in self._writers if w.is_alive()]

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

    # --- send rules -------------------------------------------------------------------

    def may_send(self, job: Job, at: datetime) -> str | None:
        """Asked at the send instant, from a worker thread: why not to send, or None."""
        if job.kind == "price":
            if at < job.kappa:
                return "unsent_early"
            late = store.to_ns(at) > store.to_ns(job.kappa) + SEND_LIMIT
            return "unsent_late" if late else None
        if self.status.of(job.model, at) != "active":
            return "unsent_model_stopped"  # C8.6
        if self._closed or at >= self.session.close:
            return "unsent_session_closed"
        if at >= job.pair.received_at + PAIR_TTL:
            return "unsent_expired"  # C8.7: strictly before r + 10 min
        return None

    # --- news worker ------------------------------------------------------------------

    def news_job(self, model: str, now: datetime) -> tuple[Job | None, list]:
        """The next headline call for `model`, and any pairs dropped as too old."""
        stopped = self.status.of(model, now) != "active"
        if self._closed or now >= self.session.close or stopped:
            return None, []
        pair, dropped = self._queues[model].pop(now)
        if pair is None:
            return None, dropped
        tag = self._pins[model].tag
        body = _encode(news_request(model, tag, pair.symbol, pair.headline))
        job = Job(next(self._seq), "news", model, pair.symbol, tag, body, pair=pair)
        return job, dropped

    # --- results (step 1) -------------------------------------------------------------

    def on_result(
        self, job: Job, outcome: CallOutcome, classified: Classified | None = None
    ) -> None:
        """Responses must arrive here in receipt order, then dispatch order. `classified`
        is the §3.3 result if a worker already computed it. However long that took, the
        response counts by its receipt stamp alone."""
        model = job.model
        at = outcome.received_at or self._clock.now()
        self.settle(at)  # step 1: deferred freezes first
        ns = lambda t: None if t is None else store.to_ns(t)  # noqa: E731
        why_not = ineligibility(  # the simulator's own rule
            ns(outcome.sent_at),
            ns(outcome.received_at),
            is_price=job.kind == "price",
            kappa=ns(job.kappa),
            sigma=ns(job.sigma),
            computed=job.i in self._cases,
            dispatched=job.seq in self._dispatched,
        )
        is_eligible = why_not is None
        if outcome.body is None:
            result = Classified("failure", outcome.failure)
            is_eligible = False
        else:
            identity = self.identities.get(model)
            if classified is None:
                result = classify(job.kind, outcome.status, outcome.body, identity, self._key)
            else:
                result = against(classified, identity, self._key)
            if self.identities.get(model) is None and result.kind == "match":
                self.identities[model] = result.identity  # smoke only: first response
        cost = result.usage.get("cost")
        self.cost_usd += cost or 0
        if result.kind == "mismatch":  # identity effects follow eligibility
            later = next_scheduled_kappa(self._calendar, at)
            with self._status_change():
                what = self.status.mismatch(model, at, is_eligible, later)
            if what:
                self.event(f"model_{what}", model, at)
                self.settle(at)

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
        answer = (result.answer or {}) if result.kind == "match" else {}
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
        cases = self._cases.get(i)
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
        del self._cases[i]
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
