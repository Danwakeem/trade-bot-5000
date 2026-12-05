"""`python -m tradebot.shadow run|after-close|download|smoke`. Run through scripts/shadow-session.

Shadow mode places NO ORDERS: there is no broker, order type or trading request here.
"""

import argparse
import contextlib
import gc
import logging
import multiprocessing
import os
import queue
import signal
import statistics
import sys
import threading
import time
import uuid
from collections import Counter, deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures import wait as wait_for
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path

from tradebot import redact, store, stream
from tradebot.afterclose import after_close
from tradebot.alpaca_data import (
    AlpacaData,
    DownloadError,
    Session,
    credentials,
)
from tradebot.clock import Clock, SteadyClock
from tradebot.decision import (
    KEY_ENV,
    KEY_PATH,
    PINNED_MODELS,
    SESSION_ESTIMATE_USD,
    CallOutcome,
    PersistentCaller,
    api_get,
    classify,
    endpoints_path,
    error_class,
    isolate_worker,
    key_allows,
    pin_endpoint,
)
from tradebot.download import FEEDS, KINDS, Unit, days_between, download, units
from tradebot.gate import WINDOW_START, GateError, ModelPin, Paths, Permit, authorize
from tradebot.market import ET
from tradebot.news import SYMBOLS
from tradebot.runner import ModelStatus, SessionRunner
from tradebot.shadowlog import ShadowLog

PRICE_WORKERS = 4 * len(SYMBOLS) * 2  # peak: 80 price calls at one bar close (plan §8.4)
WARM_BEFORE = timedelta(seconds=8)
RECHECK_BEFORE = timedelta(seconds=2)  # time to rebuild what closed since it was warmed
FINALIZE_AFTER = timedelta(seconds=4)
# Never sleep up to an event on one long timer: macOS under launchd fires those up to
# 150 ms late (T-0013), which loses a whole bar unless a frame happens to wake the driver.
NEAR_S = 0.4  # from this long before an event, wait in short slices
SLICE_S = 0.001
RETRY_S = 0.002  # between attempts on a socket that was full
COLLECT_PHASE = timedelta(seconds=30)  # after each minute: as far from tau and kappa as can be
HISTORY_SESSIONS = 25  # at least the 20 earlier full sessions rel_volume_5m needs
SMOKE_BUDGET_USD = 0.05


CLASSIFIER_PROCESSES = 4


class Classifier:
    """§3.3 classification in other PROCESSES. A thread would not do: exact arithmetic on
    an odd but valid reply is one long big-integer operation that holds the interpreter
    lock, and every thread that reads and stamps other replies would wait for it."""

    def __init__(self, processes: int = CLASSIFIER_PROCESSES):
        self._pool = ProcessPoolExecutor(
            processes,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=isolate_worker,  # no key stays in a worker's environment
        )
        # Start every process now, so that no reply ever waits for one to start.
        wait_for([self._pool.submit(time.sleep, 0.2) for _ in range(processes)])

    def submit(self, runner, job, outcome) -> Future | None:
        """None means "classify where it is handled": no body, or the pool has failed."""
        if outcome.body is None:
            return None
        identity = runner.identities.get(job.model)
        try:  # the key is not sent to the worker
            return self._pool.submit(classify, job.kind, outcome.status, outcome.body, identity)
        except Exception as error:
            print(f"classifier unavailable: {error_class(error)}", file=sys.stderr)
            return None

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)


@dataclass(eq=False)
class _Slot:
    """One connection and the thread that connects it and reads its answers. `state` says
    who may use the caller: "cold" and "ready" are idle, "taken" belongs to a call."""

    caller: object
    work: queue.SimpleQueue = field(default_factory=queue.SimpleQueue)
    state: str = "cold"
    thread: threading.Thread | None = None


class Dispatcher:
    """The price calls, built so that no transport failure spreads (T-0013).

    The driver only puts each model's calls on that model's queue. The model's SENDER
    writes them on connections already warm, never blocking: one that cannot take its bytes
    is retried, without holding up the others, until kappa+100 ms and is then unsent. Each
    connection's own thread does everything that can block: connecting, TLS and reading the
    answer. A call with no warm connection is unsent; nothing is ever connected to send it.

    News has one worker per model."""

    def __init__(
        self,
        make_caller: Callable[[], object],
        inbox: stream.Inbox,
        clock: Clock,
        workers: int = PRICE_WORKERS,
        classifier: Classifier | None = None,
    ):
        self._make_caller, self._inbox, self._clock = make_caller, inbox, clock
        self._classifier = classifier
        each = -(-workers // len(PINNED_MODELS))
        self._pools = {m: [_Slot(make_caller()) for _ in range(each)] for m in PINNED_MODELS}
        self._lock = threading.Lock()  # slot states only; never held across I/O
        self._outboxes = {m: queue.SimpleQueue() for m in PINNED_MODELS}
        self._threads = []
        for slot in self._slots():
            slot.thread = threading.Thread(target=self._connection, args=(slot,), daemon=True)
            self._threads.append(slot.thread)
        self._senders = [
            threading.Thread(target=self._sender, args=(m,), daemon=True) for m in PINNED_MODELS
        ]
        self._news_threads: list[threading.Thread] = []
        self._stop_news = threading.Event()
        for thread in self._threads + self._senders:
            thread.start()

    def _slots(self):
        return (slot for pool in self._pools.values() for slot in pool)

    def ready_connections(self) -> int:
        return sum(slot.state == "ready" for slot in self._slots())

    def warm(self) -> None:
        """Have every idle connection checked, and rebuilt if need be, in the background."""
        for slot in self._slots():
            slot.work.put(self._prepare)

    def dispatch(self, runner: SessionRunner, jobs: Sequence) -> None:
        """Hand over, in the given order. Never blocks and touches no socket."""
        for model in PINNED_MODELS:
            mine = [job for job in jobs if job.model == model]
            if mine:
                self._outboxes[model].put((runner, mine))

    # --- the connection's thread ---------------------------------------------------

    def _connection(self, slot: _Slot) -> None:
        while (work := slot.work.get()) is not None:
            try:
                work(slot)
            except Exception as error:  # a thread that dies would lose every later call
                print(f"price connection error: {error_class(error)}", file=sys.stderr)
        slot.caller.close()

    def _prepare(self, slot: _Slot) -> None:
        with self._lock:
            if slot.state == "taken":
                return
            slot.state = "cold"
        slot.caller.warm()
        self._release(slot)

    def _release(self, slot: _Slot) -> None:
        state = "ready" if slot.caller.ready() else "cold"
        with self._lock:
            slot.state = state

    def _receive(self, runner, job, sent_at, slot: _Slot) -> None:
        try:
            slot.caller.receive(sent_at, self._publisher(runner, job), self._inbox.lock)
        finally:
            self._release(slot)

    # --- the model's sender ----------------------------------------------------------

    def _sender(self, model: str) -> None:
        while (item := self._outboxes[model].get()) is not None:
            self._write(self._pools[model], *item)

    def _take(self, pool: list[_Slot]) -> _Slot | None:
        """A warm connection. One found closed is dropped, to be rebuilt by `warm`."""
        for slot in pool:
            with self._lock:
                if slot.state != "ready":
                    continue
                slot.state = "taken"
            try:
                usable = slot.caller.ready()
            except Exception:
                usable = False
            if usable:
                return slot
            self._drop(slot)
        return None

    def _drop(self, slot: _Slot) -> None:
        try:
            slot.caller.close()
        except Exception as error:
            print(f"price close error: {error_class(error)}", file=sys.stderr)
        finally:
            with self._lock:
                slot.state = "cold"

    def _write(self, pool: list[_Slot], runner, jobs: Sequence) -> None:
        """Whatever raises, every job gets one outcome and no connection stays taken."""
        unsent: dict[int, str] = {}  # published once nothing more is to be written
        held: dict[int, tuple] = {}  # (slot, send): taken here and not yet handed on
        done: set[int] = set()  # the connection's side publishes, or has
        broke = "client_error:unknown"
        try:
            for k, job in enumerate(jobs):
                slot = self._take(pool)
                if slot is None:
                    unsent[k] = "unsent_no_connection"
                    continue
                held[k] = (slot, None)
                try:
                    send = slot.caller.start(job.body, lambda at, j=job: runner.may_send(j, at))
                except Exception as error:
                    print(f"price request error: {error_class(error)}", file=sys.stderr)
                    self._drop(held.pop(k)[0])
                    unsent[k] = f"client_error:{error_class(error)}"
                    continue
                if isinstance(send, str):  # refused: nothing written, the connection is good
                    del held[k]
                    with self._lock:
                        slot.state = "ready"
                    unsent[k] = send
                    continue
                held[k] = (slot, send)
                self._push(runner, job, k, held, done)
            while held:  # sockets that were full: until kappa+100, beside one another
                # A pause, not `select`: a socket reported writable that still takes
                # nothing would make this loop spin and starve the other senders.
                time.sleep(RETRY_S)
                for k in list(held):
                    self._push(runner, jobs[k], k, held, done, retry=True, unsent=unsent)
        except Exception as error:
            broke = f"client_error:{error_class(error)}"
            print(f"price sender error: {error_class(error)}", file=sys.stderr)
        finally:
            for k, job in enumerate(jobs):
                if k in done:
                    continue
                sent_at = None
                if k in held:
                    slot, send = held.pop(k)
                    sent_at = getattr(send, "sent_at", None)
                    self._drop(slot)
                outcome = CallOutcome(sent_at, None, None, None, None, unsent.get(k, broke))
                try:
                    with self._inbox.lock:
                        self._publisher(runner, job)(outcome)
                except Exception as error:  # the rest are still published
                    print(f"price publish error: {error_class(error)}", file=sys.stderr)

    def _push(self, runner, job, k, held, done, retry=False, unsent=None) -> None:
        """One attempt at what is held for job `k`; it stays held if the socket is full."""
        slot, send = held[k]
        try:
            if retry and (why := runner.may_send(job, self._clock.now())):
                del held[k]
                unsent[k] = why
                self._drop(slot)  # part of a request may be in it
                return
            if not send.push():
                return
        except Exception as error:  # as `call` records it: connection_error, client_error
            slot.caller.failed(error, send.sent_at, self._publisher(runner, job), self._inbox.lock)
            del held[k]
            done.add(k)
            with self._lock:
                slot.state = "cold"
            return
        slot.work.put(partial(self._receive, runner, job, send.sent_at))
        del held[k]
        done.add(k)

    # --- results and news ------------------------------------------------------------

    def _publisher(self, runner, job):
        return lambda outcome: self._publish(runner, job, outcome)

    def _call(self, caller, runner, job) -> None:
        """The receipt time and the publication share the inbox lock: receipt order."""
        caller.call(
            job.body,
            may_send=lambda at: runner.may_send(job, at),
            publish=self._publisher(runner, job),
            lock=self._inbox.lock,
            sending=runner.send_lock(job),
        )

    def _publish(self, runner, job, outcome) -> None:
        pending = self._classifier.submit(runner, job, outcome) if self._classifier else None
        self._inbox.put("result", job.kind, (job, outcome, pending), at=outcome.received_at)

    def start_news(self, runner: SessionRunner) -> None:
        for model in PINNED_MODELS:
            thread = threading.Thread(target=self._news_worker, args=(runner, model), daemon=True)
            self._news_threads.append(thread)
            thread.start()

    def _news_worker(self, runner: SessionRunner, model: str) -> None:
        """One request at a time, on its own connection (plan §2.1)."""
        caller = self._make_caller()
        while not self._stop_news.is_set():
            job, dropped = runner.news_job(model, self._clock.now())
            if dropped:
                self._inbox.put("dropped", model, dropped)
            if job is None:
                self._stop_news.wait(0.05)
                continue
            self._call(caller, runner, job)
        caller.close()

    def stop(self) -> None:
        """Wait for calls in flight; nothing new is started."""
        self._stop_news.set()
        for outbox in self._outboxes.values():
            outbox.put(None)
        for thread in self._senders:  # they hand work to the connections: first
            thread.join(5)
        for slot in self._slots():
            slot.work.put(None)
        for thread in self._threads + self._news_threads:
            thread.join(5)


def guarded(runner: SessionRunner, work: Callable[[], None]) -> None:
    """One failed step must not end the session: it is counted and printed, and whatever
    it would have recorded is simply missing (so it can never become a decision)."""
    try:
        work()
    except Exception as error:
        runner.counts[f"internal_error:{error_class(error)}"] += 1
        print(f"internal error: {error_class(error)}", file=sys.stderr)


def _classifying(item: tuple) -> bool:
    _, kind, _, payload = item
    return (
        kind == "result" and len(payload) > 2 and payload[2] is not None and (not payload[2].done())
    )


def process(runner: SessionRunner, items: Sequence[tuple], block: bool = True) -> list[tuple]:
    """In receipt order; replies received at the same instant in dispatch order (step 1).

    Without `block`, stop at the first reply still being classified and return it and what
    follows, to be handled later in the same order."""

    def order(item: tuple) -> tuple:
        at, kind, _, payload = item
        return (at, 0, payload[0].seq) if kind == "result" else (at, 1, 0)

    ordered = sorted(items, key=order)
    for n, item in enumerate(ordered):
        if not block and _classifying(item):
            return ordered[n:]
        guarded(runner, lambda item=item: _process_one(runner, *item))
    return []


def _process_one(runner: SessionRunner, at, kind: str, source: str, payload) -> None:
    if kind == "frame":
        stream.feed(runner, source, payload, at)
    elif kind == "result":
        job, outcome, *pending = payload
        classified = None
        if pending and pending[0] is not None:
            try:
                classified = pending[0].result()
            except Exception as error:  # a dead worker: classify here instead
                runner.event("classifier_failed", error_class(error), at)
        runner.on_result(job, outcome, classified)
    elif kind == "lost":
        runner.event(f"{source}_closed", "", at)
        if source == "news":
            runner.on_news_connection(False, at)
    elif kind == "error":
        runner.event(f"{source}_stream_error", str(int(payload)), at)
    elif kind == "dropped":
        runner.pair_dropped(source, payload)
    elif kind == "ntp":
        runner.event("clock_offset_ms", str(payload), at)


def drive(events: list[tuple], runner: SessionRunner, inbox: stream.Inbox, clock: Clock) -> None:
    """Run `(when, action)` events and what arrives, merged in timestamp order (§4.1).

    Nothing received after the next action's time is handled before that action, however
    late the driver is: an overdue snapshot runs before any later reply. Items received AT
    its time come first (step 1 before step 6)."""
    pending = deque(sorted(events, key=lambda e: e[0]))
    held: list[tuple] = []  # received, not yet due
    while pending:
        when, action = pending[0]
        now = clock.now()  # read before draining: if over, the drain has all of `when`
        wait = (when - now).total_seconds()
        timeout = wait_slice(wait)
        if held:  # something may be waiting only for its classification
            timeout = min(timeout, 0.005)
        held += inbox.drain(timeout)
        due = [x for x in held if x[0] <= when]
        later = [x for x in held if x[0] > when]
        # Step order: what was received by `when` is handled before its action, so once the
        # action is due this waits for any classification still running.
        held = process(runner, due, block=wait < 0) + later
        if wait < 0:  # `when` is over
            guarded(runner, action)
            pending.popleft()
    process(runner, held)


def wait_slice(wait_s: float) -> float:
    """How long the driver may block when its next event is `wait_s` away."""
    if wait_s < 0:
        return 0
    return min(wait_s - NEAR_S, 0.2) if wait_s > NEAR_S + SLICE_S else SLICE_S


@contextlib.contextmanager
def collector_paused():
    """No automatic garbage collection: a full one stops every thread for tens of
    milliseconds, at any moment. `collect_events` collects between snapshots instead.
    What exists now is set aside, so that those collections stay short."""
    was_enabled = gc.isenabled()
    gc.collect()
    gc.freeze()
    gc.disable()
    try:
        yield
    finally:
        gc.unfreeze()
        if was_enabled:
            gc.enable()


def collect_events(session: Session, start: datetime, end: datetime) -> list[tuple]:
    """A collection in the middle of every minute from `start` to `end`."""
    minute = timedelta(minutes=1)
    at = session.open + COLLECT_PHASE
    at += -((at - start) // minute) * minute  # the first such instant not before `start`
    events = []
    while at < end:
        events.append((at, gc.collect))
        at += minute
    return events


def bar_events(
    session: Session,
    bars: Sequence[int],
    runner: SessionRunner,
    dispatcher,
    flush: Callable[[], None],
) -> list[tuple]:
    events = []
    for i in bars:
        events.append((session.kappa(i) - WARM_BEFORE, dispatcher.warm))
        events.append((session.kappa(i) - RECHECK_BEFORE, dispatcher.warm))
        events.append(
            (session.kappa(i), lambda i=i: dispatcher.dispatch(runner, runner.snapshot(i)))
        )

        events.append((session.sigma(i), lambda i=i: runner.note_outage_at_sigma(i)))

        def after(i=i):
            runner.finalize(i)
            flush()

        events.append((session.kappa(i) + FINALIZE_AFTER, after))
    return events


class _Flusher:
    """Writes recorded stream data off the main thread, away from snapshot times."""

    def __init__(self, recorder: store.Recorder):
        self._recorder = recorder
        self._thread: threading.Thread | None = None
        self.failed = 0

    def __call__(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._write, daemon=True)
        self._thread.start()

    def _write(self) -> None:
        try:
            self._recorder.flush()
        except Exception as error:
            self.failed += 1
            print(f"recording flush failed: {error_class(error)}", file=sys.stderr)

    def close(self) -> None:
        if self._thread is not None:
            self._thread.join(60)
        self._write()


def history_sessions(calendar: list[Session], day: date) -> list[Session]:
    """The earlier full sessions whose IEX volumes the features need, oldest first."""
    return [s for s in calendar if s.day < day and s.full][-HISTORY_SESSIONS:]


def earlier_volumes(paths: Paths, sessions: list[Session], symbols: Sequence[str]) -> dict:
    out: dict[str, list] = {s: [] for s in symbols}
    for session in sessions:
        open_ns = store.to_ns(session.open)
        for symbol in symbols:
            unit = Unit("bars", "iex", symbol, session.day)
            if not unit.done(paths):
                raise GateError("warm-up history is incomplete; features would be wrong")
            rows = store.read_columns(unit.path(paths), "ts_ns, volume")
            volumes = {}
            for ts_ns, volume in rows:
                i = (ts_ns - open_ns) // 60_000_000_000
                if 0 <= i < 390:
                    volumes[i] = float(int(volume))  # a feature input (C5)
            if volumes:  # "sessions with IEX data"
                out[symbol].append(volumes)
    return out


def fetch_history(
    permit: Permit, source, calendar: list[Session], day: date, symbols: Sequence[str]
) -> dict:
    sessions = history_sessions(calendar, day)
    wanted = units(["bars"], ["iex"], symbols, [s.day for s in sessions])
    counts = download(wanted, source, permit, report=lambda line: None)
    if counts["failed"]:  # one more pass: a missing day would refuse the whole session
        counts = download(wanted, source, permit, report=print)
    print(f"warm-up history: {counts}")
    return earlier_volumes(permit.paths, sessions, symbols)


def todays_session(calendar: list[Session], now: datetime) -> Session:
    day = now.astimezone(ET).date()
    session = next((s for s in calendar if s.day == day), None)
    if session is None:
        raise GateError(f"{day} is not a regular session")
    if now >= session.close:
        raise GateError(f"the {day} session has closed")
    return session


def require_budget(key: str, needed_usd: float, get=api_get) -> None:
    """`GET /api/v1/key` before a batch (D-0008, plan §8.4). The balance is not shown."""
    status, body = get(KEY_PATH, key)
    if not key_allows(status, body, needed_usd):
        raise GateError(
            f"OpenRouter key check failed (HTTP {int(status)}) or less than "
            f"${needed_usd} of its limit remains"
        )


def openrouter_key() -> str:
    key = os.environ.get(KEY_ENV, "").strip()
    if not key or not key.isascii() or not key.isprintable():
        raise GateError("OPENROUTER_API_KEY is missing or malformed; use scripts/with-keys")
    return key


def run_session(
    permit: Permit,
    session: Session,
    calendar: list[Session],
    earlier: dict,
    key: str,
    clock: Clock,
    bars: Sequence[int],
    symbols: Sequence[str],
    start_streams: Callable[[stream.Inbox, SessionRunner], tuple[list, Callable]],
    make_caller: Callable[[], object] | None = None,
    end: datetime | None = None,
    workers: int = PRICE_WORKERS,
    smoke_pins: dict | None = None,
) -> SessionRunner:
    """Wire the runner to streams, workers and the schedule, and run until `end`.

    The permit decides: an evaluation run needs its M0 and takes pins, identities, feed
    and entitlement from it. `start_streams(inbox, runner)` returns the scheduled events
    that start and stop the data sources, and a function that stops what still runs."""
    permit.require_snapshot(session.day)  # before anything is opened or connected
    m0 = None if permit.smoke else permit.require_m0()
    sha = "smoke" if m0 is None else m0.sha256
    pins = dict(smoke_pins or {}) if m0 is None else m0.models
    entitled = True if m0 is None else m0.news_entitlement
    redact.register(key)
    paths = permit.paths
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    day = session.day.isoformat()
    log = ShadowLog(permit)
    inbox = stream.Inbox(clock)
    dispatcher = None
    classifier = None
    flusher = None
    stop_streams = None
    runner = None
    try:
        status = ModelStatus(permit, sha, pins)
        recorder = store.Recorder(permit, paths.shadow / "recorded" / f"date={day}", run_id)
        seen: dict[str, list] = {}
        for row in log.rows(
            "SELECT model, article_id, symbol FROM calls WHERE session = ? AND kind = 'news'",
            [day],
        ):
            seen.setdefault(row["model"], []).append((row["article_id"], row["symbol"]))
        runner = SessionRunner(
            permit, session, status, log, recorder, earlier, clock, run_id, calendar,
            symbols=symbols, seen_pairs=seen, smoke_pins=smoke_pins, key=key,
        )  # fmt: skip
        log.add(
            "runs",
            {
                "run_id": run_id,
                "session": day,
                "started_at": clock.now(),
                "smoke": permit.smoke,
                "m0_sha256": sha,
                "exec_feed": None if m0 is None else m0.exec_feed,
                "news_entitlement": entitled,
            },
        )
        flusher = _Flusher(recorder)
        classifier = Classifier()
        dispatcher = Dispatcher(
            make_caller or (lambda: PersistentCaller(key, clock)),
            inbox,
            clock,
            workers,
            classifier,
        )
        if entitled:
            dispatcher.start_news(runner)

        def check_clock() -> None:
            if hasattr(clock, "wall_offset"):
                moved = clock.wall_offset() / timedelta(milliseconds=1)
                runner.event("wall_minus_bot_clock_ms", f"{moved:.1f}")
            threading.Thread(
                target=lambda: inbox.put("ntp", "bot", stream.sntp_offset_ms()), daemon=True
            ).start()

        now = clock.now()
        due = [i for i in bars if session.sigma(i) > now]
        if len(due) < len(bars):
            runner.event("snapshots_missed_before_start", str(len(bars) - len(due)))
        events, stop_streams = start_streams(inbox, runner)
        events += bar_events(session, due, runner, dispatcher, flusher)
        end = end or session.close + timedelta(seconds=5)
        if not permit.smoke:
            at = now
            while at < end:
                events.append((at, check_clock))
                at += timedelta(minutes=30)
        events += collect_events(session, now, end)
        events.append((session.close, runner.close))
        events.append((end, lambda: None))
        with collector_paused():
            drive([e for e in events if e[0] <= end], runner, inbox, clock)
    finally:
        if stop_streams:
            stop_streams()
        if dispatcher:
            dispatcher.stop()
        if runner:
            runner.close()
            process(runner, inbox.drain(everything=True))
            runner.join_commits()
            for i in bars:
                runner.finalize(i)
        if classifier:
            classifier.close()
        if flusher:
            flusher.close()
        log.close()
    return runner


def live_streams(session: Session, news_entitlement: bool, alpaca_keys: tuple[str, str]):
    def start(inbox: stream.Inbox, runner: SessionRunner):
        bars = stream.stock_stream(*alpaca_keys, runner.symbols, inbox)
        news = stream.news_stream(*alpaca_keys, inbox) if news_entitlement else None
        # Both streams start at 08:55, or at once if that has passed.
        events = [(session.news_connect, bars.start)]
        if news:
            events.append((session.news_connect, news.start))

            def close_news():  # the news stream disconnects at the close (§2.1)
                news.stop()

            events.append((session.close, close_news))

        def stop():
            if news:
                news.stop()
            bars.stop()

        return events, stop

    return start


def cmd_run(args) -> int:
    permit = authorize(args.data, smoke=False)
    permit.require_m0()  # no shadow snapshot before M0 (D-0017)
    keys = credentials()
    key = openrouter_key()
    redact.register(*keys, key)
    clock = SteadyClock()
    source = AlpacaData()
    today = clock.now().astimezone(ET).date()
    # Two weeks ahead: a deferred freeze takes effect at a later session's first kappa.
    calendar = source.calendar(today - timedelta(days=70), today + timedelta(days=14))
    session = todays_session(calendar, clock.now())
    require_budget(key, SESSION_ESTIMATE_USD["full" if session.full else "half"])
    earlier = fetch_history(permit, source, calendar, session.day, sorted(SYMBOLS))
    print(f"session {session.day}: waiting; no orders are ever placed")
    sys.stdout.flush()
    entitled = permit.require_m0().news_entitlement
    # A fresh clock: the anchor is taken after the downloads.
    runner = run_session(
        permit, session, calendar, earlier, key, SteadyClock(), list(session.eligible_bars()),
        sorted(SYMBOLS), live_streams(session, entitled, keys),
    )  # fmt: skip
    print_counts(runner)
    return 0


def print_counts(runner: SessionRunner) -> None:
    for name, count in sorted(runner.counts.items()):
        print(f"{count:8d}  {name}")
    print(f"OpenRouter usage this run: ${runner.cost_usd:.5f}")


def cmd_after_close(args) -> int:
    permit = authorize(args.data, smoke=False)
    permit.require_m0()
    source = AlpacaData()
    now = datetime.now(UTC)
    day = args.date or now.astimezone(ET).date()
    calendar = source.calendar(day - timedelta(days=30), day)
    session = next((s for s in calendar if s.day == day), None)
    if session is None:
        raise GateError(f"{day} is not a regular session")
    log = ShadowLog(permit)
    try:
        results = after_close(permit, session, calendar, source, log, now)
    finally:
        log.close()
    for summary in results:
        print(
            f"{summary['session']}: download_complete={summary['download_complete']} "
            f"seal_ok={summary['seal_ok']} "
            f"execution_ok={summary['execution_ok']} support_ok={summary['support_ok']} "
            f"sample_day={summary['sample_day']} support_cases={summary['cases']['support']}"
            f"/{summary['eligible_cases']}"
        )
    return 0 if all(s["download_complete"] and s["seal_ok"] for s in results) else 1


def cmd_download(args) -> int:
    permit = authorize(args.data, smoke=args.smoke)
    wanted = units(args.kinds, args.feeds, args.symbols, days_between(args.start, args.end))
    counts = download(wanted, AlpacaData, permit)  # gated before the source is even made
    print(counts)
    return 0 if not counts["failed"] else 1


# --- smoke -----------------------------------------------------------------------------


class ShiftedClock(SteadyClock):
    """The real clock, read as if it were `offset` earlier: for replaying a past minute."""

    def __init__(self, offset: timedelta):
        super().__init__(wall=lambda: datetime.now(UTC) - offset)


def test_stream_check(keys: tuple[str, str], clock: Clock, seconds: float) -> Counter:
    """The real stream code against Alpaca's test stream (invented symbol FAKEPACA)."""
    inbox = stream.Inbox(clock)
    connection = stream.stock_stream(*keys, ["FAKEPACA"], inbox, url=stream.TEST_STREAM_URL)
    counts: Counter = Counter()
    connection.start()
    deadline = clock.now() + timedelta(seconds=seconds)
    try:
        while clock.now() < deadline:
            for _, kind, _, payload in inbox.drain(0.5):
                if kind != "frame":
                    counts[kind] += 1
                    continue
                for message in stream.decode(payload):
                    counts[f"msg:{message.get('T')}"] += 1
    finally:
        connection.stop()
    return counts


def replay_messages(paths: Paths, session: Session, symbol: str, bars: Sequence[int], headlines):
    """Pre-window data as `(receipt time, source, message)`, receipt times assumed."""
    messages = []
    unit = Unit("bars", "iex", symbol, session.day)
    columns = "ts_ns, open, high, low, close, volume, vwap"
    for ts_ns, o, h, low, c, v, vw in store.read_columns(unit.path(paths), columns):
        message = {"T": "b", "S": symbol, "t": _rfc3339(ts_ns)}
        prices = map(Decimal, (o, h, low, c, vw))
        message |= dict(zip(("o", "h", "l", "c", "vw"), prices, strict=True)) | {"v": int(v)}
        received = _instant(ts_ns) + timedelta(seconds=60.2)
        if received <= session.kappa(bars[-1]):
            messages.append((received, "stocks", message))
    unit = Unit("quotes", "iex", symbol, session.day)
    first = store.to_ns(session.tau(bars[0]) - timedelta(minutes=2))
    last = store.to_ns(session.kappa(bars[-1]))
    rows = store.read_columns(
        unit.path(paths),
        "ts_ns, bid, ask, bid_size, ask_size",
        f"ts_ns BETWEEN {first} AND {last}",
        "ts_ns",
    )
    for ts_ns, bid, ask, bid_size, ask_size in rows:
        message = {"T": "q", "S": symbol, "t": _rfc3339(ts_ns)}
        message |= {
            "bp": Decimal(bid),
            "ap": Decimal(ask),
            "bs": int(bid_size),
            "as": int(ask_size),
        }
        messages.append((_instant(ts_ns) + timedelta(milliseconds=50), "stocks", message))
    messages.append((session.news_connect, "news", {"T": "subscription"}))
    at = session.kappa(bars[0]) - timedelta(seconds=15)
    for news_id, headline, created, updated in headlines:
        message = {"T": "n", "id": news_id, "symbols": [symbol], "headline": headline}
        message |= {"created_at": _rfc3339(created), "updated_at": _rfc3339(updated)}
        messages.append((at, "news", message))
    return sorted(messages, key=lambda m: m[0])


def _instant(ns: int) -> datetime:
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=ns // 1000)


def _rfc3339(ns: int) -> str:
    return f"{_instant(ns):%Y-%m-%dT%H:%M:%S}.{ns % 1_000_000_000:09d}Z"


def replay_streams(messages: list):
    """Feed recorded messages into the inbox when the (shifted) clock reaches them."""

    def start(inbox: stream.Inbox, runner: SessionRunner):
        stopped = threading.Event()
        clock = runner._clock

        def run():
            for at, source, message in messages:
                while not stopped.is_set() and (wait := (at - clock.now()).total_seconds()) > 0:
                    stopped.wait(min(wait, 0.2))
                if stopped.is_set():
                    return
                inbox.put("frame", source, [message], at=at)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def stop():
            stopped.set()
            thread.join(5)

        return [], stop

    return start


def percentiles(values: list[float]) -> str:
    if not values:
        return "n=0"
    return (
        f"n={len(values)} min={min(values):.0f} median={statistics.median(values):.0f} "
        f"max={max(values):.0f}"
    )


def smoke_report(permit: Permit) -> None:
    """Counts, latencies, served identities and spend. No prices, features or balances."""
    log = ShadowLog(permit)
    try:
        latest = log.rows("SELECT max(run_id) AS r FROM runs")[0]["r"]
        where = [latest]
        for kind in ("price", "news"):
            calls = log.rows(
                "SELECT c.*, s.kappa AS k FROM calls c LEFT JOIN snapshots s ON s.run_id = "
                "c.run_id AND s.symbol = c.symbol AND s.i = c.i WHERE c.run_id = ? AND kind = ?",
                [latest, kind],
            )
            latencies = [c["latency_ms"] for c in calls if c["latency_ms"] is not None]
            print(f"{kind} calls: {len(calls)}; latency ms: {percentiles(latencies)}")
            if kind == "price":
                sends = [
                    (c["sent_at"] - c["k"]).total_seconds() * 1000 for c in calls if c["sent_at"]
                ]
                print(f"  sent after kappa, ms: {percentiles(sends)}")
        for title, sql in (
            (
                "outcomes",
                "SELECT model, kind, class, coalesce(reason, 'used') AS reason, count(*) AS n "
                "FROM calls WHERE run_id = ? GROUP BY ALL ORDER BY ALL",
            ),
            (
                "served identities",
                "SELECT model, served_model, provider, count(*) AS n FROM calls WHERE run_id = ? "
                "AND served_model IS NOT NULL GROUP BY ALL ORDER BY ALL",
            ),
            (
                "snapshots",
                "SELECT decidable, news_covered, support, reasons, count(*) AS n FROM snapshots "
                "WHERE run_id = ? GROUP BY ALL ORDER BY ALL",
            ),
            (
                "decisions",
                "SELECT variant, reason, from_no_news, count(*) AS n FROM decisions "
                "WHERE run_id = ? GROUP BY ALL ORDER BY ALL",
            ),
        ):
            print(f"{title}:")
            for row in log.rows(sql, where):
                print("  " + " ".join(f"{k}={v}" for k, v in row.items()))
    finally:
        log.close()


def cmd_smoke(args) -> int:
    if args.date >= WINDOW_START:
        raise GateError("the smoke test replays pre-window data only (before 2026-11-17)")
    permit = authorize(args.data, smoke=True)
    paths = permit.paths
    keys = credentials()
    key = openrouter_key()
    redact.register(*keys, key)
    require_budget(key, SMOKE_BUDGET_USD)
    if args.stream_seconds > 0:
        counts = test_stream_check(keys, SteadyClock(), args.stream_seconds)
        print(f"test stream ({args.stream_seconds:.0f} s): {dict(sorted(counts.items()))}")
    source = AlpacaData()
    calendar = source.calendar(args.date - timedelta(days=70), args.date + timedelta(days=7))
    session = next((s for s in calendar if s.day == args.date), None)
    if session is None:
        raise GateError(f"{args.date} is not a regular session")
    symbols = [args.symbol]
    earlier = fetch_history(permit, source, calendar, session.day, symbols)
    today = [session.day]
    wanted = units(["bars", "quotes"], ["iex"], symbols, today)
    wanted += units(["news"], [], symbols, today)
    print(f"replay day: {download(wanted, source, permit, report=lambda line: None)}")

    pins = {}
    for model in PINNED_MODELS:
        status, body = api_get(endpoints_path(model))
        pin = pin_endpoint(status, body, model)
        print(f"endpoint {model}: HTTP {status} " + (f"tag={pin[0]}" if pin else "no endpoint"))
        pins[model] = ModelPin(*(pin or ("", "")), None, None if pin else "no endpoint")

    bars = list(range(args.bar, args.bar + args.bars))
    rows = store.read_columns(
        Unit("news", "", args.symbol, session.day).path(paths),
        "news_id, headline, epoch_us(created_at) * 1000, epoch_us(updated_at) * 1000",
        order="updated_at, news_id",
    )
    messages = replay_messages(paths, session, args.symbol, bars, rows[: args.headlines])
    print(f"replaying {len(messages)} messages, {len(bars)} bars, {min(len(rows), args.headlines)}"
          " headlines; receipt times are assumed")  # fmt: skip
    first = session.kappa(bars[0]) - timedelta(seconds=20)
    clock = ShiftedClock(datetime.now(UTC) - first)
    # Each smoke run starts afresh (open_paths has checked these are not links into the
    # evaluation data): otherwise headlines judged last time would not be sent again.
    for stale in (paths.shadow / "model_status.json", paths.log):
        store.discard(permit, stale)
    runner = run_session(
        permit, session, calendar, earlier, key, clock, bars, symbols,
        replay_streams(messages), end=session.kappa(bars[-1]) + FINALIZE_AFTER + timedelta(
            seconds=1
        ), workers=8, smoke_pins=pins,
    )  # fmt: skip
    smoke_report(permit)
    print_counts(runner)
    return 0


def default_data() -> Path:
    return Path(os.environ.get("TRADEBOT_DATA") or Path(__file__).parents[2] / "data")


class _Parser(argparse.ArgumentParser):
    """A parse error never repeats what was typed: it could be a key."""

    def error(self, message: str):
        self.exit(2, f"{self.prog}: invalid arguments (see --help)\n")


def parser() -> argparse.ArgumentParser:
    out = _Parser(prog="shadow-session", description=__doc__, allow_abbrev=False)
    out.add_argument("--data", type=Path, default=default_data(), help="data directory")
    commands = out.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="record today's regular session in shadow mode")
    after = commands.add_parser("after-close", help="execution quotes, final bars, coverage")
    after.add_argument("--date", type=date.fromisoformat)
    down = commands.add_parser("download", help="historical bars, quotes and news")
    down.add_argument("--start", type=date.fromisoformat, required=True)
    down.add_argument("--end", type=date.fromisoformat, required=True)
    down.add_argument("--symbols", nargs="+", default=list(SYMBOLS), choices=SYMBOLS)
    down.add_argument("--kinds", nargs="+", default=list(KINDS), choices=KINDS)
    down.add_argument("--feeds", nargs="+", default=list(FEEDS), choices=FEEDS)
    down.add_argument("--smoke", action="store_true", help="write to <data>/smoke")
    smoke = commands.add_parser("smoke", help="tiny live check on pre-window data")
    smoke.add_argument("--smoke", action="store_true", required=True, help="confirm smoke mode")
    smoke.add_argument("--date", type=date.fromisoformat, default=date(2026, 10, 15))
    smoke.add_argument("--symbol", default="AAPL", choices=SYMBOLS)
    smoke.add_argument("--bar", type=int, default=60)
    smoke.add_argument("--bars", type=int, default=3, choices=range(1, 6))
    smoke.add_argument("--headlines", type=int, default=2, choices=range(0, 6))
    smoke.add_argument("--stream-seconds", type=float, default=65)
    return out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    with redact.guard():  # everything printed or logged from here is scrubbed, parsing too
        logging.basicConfig(level=logging.WARNING, force=True, stream=sys.stderr)
        try:
            if any(redact.scrub(a) != a for a in argv):
                print("shadow-session: refused: never pass a key as an argument", file=sys.stderr)
                return 2
            args = parser().parse_args(argv)
            args.data = args.data.expanduser()
            return _dispatch_command(args)
        finally:
            logging.basicConfig(force=True, stream=sys.__stderr__)


def _dispatch_command(args) -> int:
    stream.quiet_libraries()
    signal.signal(signal.SIGTERM, _interrupt)
    commands = {"run": cmd_run, "after-close": cmd_after_close}
    commands |= {"download": cmd_download, "smoke": cmd_smoke}
    try:
        return commands[args.command](args)
    except (GateError, DownloadError) as refusal:
        print(f"shadow-session: refused: {refusal}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("shadow-session: interrupted", file=sys.stderr)
        return 130
    except Exception as error:  # messages and tracebacks could carry request data
        trace = error.__traceback__
        while trace and trace.tb_next:
            trace = trace.tb_next
        where = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}"
        print(f"shadow-session: failed: {error_class(error)} at {where}", file=sys.stderr)
        return 1


def _interrupt(*_) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    sys.exit(main())
