"""T-0013: price calls leave on time. The first live session lost whole bars because the
driver slept on one timer up to kappa, and macOS under launchd fires those up to 150 ms
late unless a frame happens to wake it."""

import contextlib
import gc
import http.client
import json
import os
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace

import dispatch_load
import pytest
from plan_helpers import SESSION, ms, warm_up

from tradebot import shadow, stream
from tradebot.clock import SimulatedClock, SteadyClock
from tradebot.decision import PINNED_MODELS, PersistentCaller, Send

# taken at import, before conftest's guard replaces them for each test
REAL = {name: getattr(socket.socket, name) for name in ("connect", "connect_ex")}
RESOLVE = socket.getaddrinfo


@pytest.fixture
def loopback(monkeypatch):
    """This machine only: the benchmark's two stand-in servers. All else stays refused."""
    refused = socket.socket.connect

    def only_local(real):
        def connect(sock, address):
            return (real if address[0] == "127.0.0.1" else refused)(sock, address)

        return connect

    for name, real in REAL.items():
        monkeypatch.setattr(socket.socket, name, only_local(real))
    resolve_refused = socket.getaddrinfo

    def resolve(host, *args, **kwargs):
        return (RESOLVE if host == "127.0.0.1" else resolve_refused)(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


class CoalescingInbox:
    """A quiet feed on a Mac that coalesces timers: nothing arrives, a long wait is 150 ms
    late and a very short one 7 ms (measured under launchd)."""

    def __init__(self, clock):
        self.clock = clock

    def drain(self, wait_s=0, everything=False):
        if wait_s > 0:
            late = 150 if wait_s > 0.01 else 7
            self.clock.advance(wait_s * 1000 + late)
        else:
            self.clock.advance(0.01)
        return []


@pytest.mark.parametrize("away_ms", [30, 200, 410, 600, 4_000, 52_000])
def test_the_driver_is_on_time_when_long_timers_fire_late(away_ms):
    clock = SimulatedClock(SESSION.open)
    when = SESSION.open + ms(away_ms)
    ran = []
    shadow.drive([(when, lambda: ran.append(clock.now()))], None, CoalescingInbox(clock), clock)
    # 30 ms: shorter than the late long timer itself, so no wait could have been long
    assert timedelta() <= ran[0] - when <= ms(10), ran[0] - when


# Not the plan's 100 ms: shared CI machines stall for longer. Isolation needs only that
# nothing waits on the spoilt socket, whose blocking write would take its 1 s timeout.
REQUEST_BUDGET = ms(500)
# Loose, for shared CI machines; a blocking write would take the socket's 1 s timeout.
# The margin under 100 ms is measured by the launchd runs of `dispatch_load.py`.
RETURNS_MS = 100
ANSWER = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}"


@dataclass
class Job:
    model: str
    n: int
    kappa: datetime
    kind: str = "price"

    @property
    def body(self):
        return str(self.n).encode()


class Rules:
    """The send rule of the plan, on the real clock; records nothing else."""

    def __init__(self, clock):
        self.clock, self.sent = clock, {}

    def may_send(self, job, at):
        if at > job.kappa + REQUEST_BUDGET:
            return "unsent_late"
        self.sent[job.n] = (at - job.kappa) / ms(1)
        return None


class Peer:
    """A real socket pair per connection: our `HTTPConnection` end and a server end."""

    def __init__(self, stalled=False, closed=False):
        self.near, self.far = socket.socketpair()
        self.near.settimeout(1.0)  # production's, which a blocking write would wait out
        if stalled:  # the peer reads nothing and our send buffer is already full
            self.near.setblocking(False)
            with contextlib.suppress(BlockingIOError):
                while True:
                    self.near.send(b"x" * 65536)
            self.near.settimeout(1.0)
        elif closed:  # a stale keep-alive connection: the server has hung up
            self.far.close()
        else:
            threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        with contextlib.suppress(OSError):
            while self.far.recv(65536):  # a request is one write
                time.sleep(0.3)  # a real answer takes hundreds of milliseconds
                self.far.sendall(ANSWER)


class PairConnection(http.client.HTTPConnection):
    def __init__(self, peer, connected, slow_s=0.0):
        super().__init__("local", timeout=1)
        self.peer, self.connected, self.slow_s = peer, connected, slow_s

    def connect(self):  # stands for TCP and TLS setup
        self.connected.append(threading.current_thread())
        time.sleep(self.slow_s)
        self.sock = self.peer.near


def fan_out(fault=None, slot=0, per_model=20, rules_type=Rules, after=None):
    """The peak bar: 80 calls, 20 for each model. `fault` spoils one connection of the
    first model. Returns the rules, the outcomes, the dispatch time and who connected."""
    clock = SteadyClock()
    inbox = stream.Inbox(clock)
    connected: list = []
    made: list = []

    def make_caller():
        n = len(made)
        made.append(n)
        faulty = fault if n == slot else None
        peers = [Peer(stalled=faulty == "stalled")]

        def connect():
            if peers[-1].near.fileno() < 0:  # dropped: the next connection is a good one
                peers.append(Peer())
            if len(peers) > 1 or faulty != "never connects":
                return PairConnection(peers[-1], connected)
            return PairConnection(peers[-1], connected, slow_s=3)

        caller = PersistentCaller("k" * 20, clock, connect=connect)
        caller.peers = peers
        if faulty == "stalled":
            caller._dead = lambda caller=caller: caller._connection is None
        return caller

    dispatcher = shadow.Dispatcher(make_caller, inbox, clock, workers=4 * per_model)
    usable = 4 * per_model - (fault == "never connects")
    dispatcher.warm()
    end = time.monotonic() + 10
    while dispatcher.ready_connections() < usable:
        assert time.monotonic() < end
        time.sleep(0.005)
    if fault == "stale":  # hung up after the last readiness check
        dispatcher._pools[PINNED_MODELS[0]][slot].caller.peers[0].far.shutdown(socket.SHUT_RDWR)
    before = len(connected)
    kappa = clock.now()
    jobs = [Job(m, k * 100 + n, kappa) for k, m in enumerate(PINNED_MODELS) for n in range(20)]
    rules = rules_type(clock)
    began = time.perf_counter()
    dispatcher.dispatch(rules, jobs)
    took_ms = (time.perf_counter() - began) * 1000
    outcomes: dict = {}
    end = time.monotonic() + 10
    while len(outcomes) < len(jobs):
        assert time.monotonic() < end, f"{len(outcomes)} of {len(jobs)} published"
        for _, _, _, (job, outcome, _) in inbox.drain(0.01, everything=True):
            assert job.n not in outcomes
            outcomes[job.n] = outcome
    during = connected[before:]
    if after:
        after(dispatcher)
    dispatcher.stop()
    return rules, outcomes, took_ms, during


def failures(outcomes):
    return {n: o.failure for n, o in outcomes.items() if o.failure}


def test_every_call_of_the_peak_bar_leaves_on_time():
    rules, outcomes, took_ms, during = fan_out()
    assert failures(outcomes) == {} and not during
    assert took_ms < RETURNS_MS


@pytest.mark.parametrize("slot", [0, 1, 19])
def test_one_stalled_warm_socket_costs_only_its_own_call(slot):
    """The reviewer's case: it held the one writer for a second and 79 calls were lost."""
    rules, outcomes, took_ms, during = fan_out("stalled", slot)
    assert took_ms < RETURNS_MS and not during  # the dispatching thread never waits
    assert list(failures(outcomes).values()) == ["unsent_late"]
    (n,) = failures(outcomes)
    assert n < 100 and outcomes[n].sent_at is None  # the first model's, counted unsent
    others = [at for k, at in rules.sent.items() if k != n]
    assert len(others) == 79  # none waited for it


def test_a_stalled_tls_write_is_given_up_at_the_deadline_without_blocking(tmp_path):
    """The same on TLS, where a full socket raises rather than returns."""
    certificate, key = dispatch_load._certificate(tmp_path)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(certificate, key)
    client = ssl.create_default_context(cafile=certificate)
    client.check_hostname = False
    near, far = socket.socketpair()
    accepted: list = []
    thread = threading.Thread(
        target=lambda: accepted.append(server.wrap_socket(far, server_side=True))
    )
    thread.start()
    tls = client.wrap_socket(near, server_hostname="localhost")
    thread.join(10)
    tls.setblocking(False)
    with contextlib.suppress(BlockingIOError):  # fill the socket under TLS; nobody reads
        while True:
            os.write(tls.fileno(), b"x" * 65536)
    tls.settimeout(1.0)
    send = Send(tls, SESSION.open, b"y" * 2000)
    began = time.perf_counter()
    assert [send.push(), send.push()] == [False, False]
    assert (time.perf_counter() - began) * 1000 < 20
    tls.close()
    accepted[0].close()


@pytest.mark.parametrize("where", ["may_send", "push", "pause"])
def test_a_raise_while_retrying_still_publishes_all_and_frees_the_connection(where, monkeypatch):
    def boom(*args):
        raise RuntimeError("synthetic")

    asked: list = []

    class Raising(Rules):
        def may_send(self, job, at):
            if job.n == 0:
                asked.append(at)
                if where == "may_send" and len(asked) > 1:  # the first is `start`'s
                    boom()
            return super().may_send(job, at)

    plain = Send.push
    tries: list = []

    def push(send):
        done = plain(send)
        if not done:
            tries.append(send)
            if where == "push" and len(tries) > 1:
                boom()
        return done

    monkeypatch.setattr(Send, "push", push)
    if where == "pause":  # not one job's error: the whole retry loop ends
        monkeypatch.setattr(shadow, "time", SimpleNamespace(sleep=boom))

    def next_bar(dispatcher):
        warm_up(dispatcher, 80)  # every connection comes back, the spoilt one included

    rules, outcomes, _, _ = fan_out("stalled", 0, rules_type=Raising, after=next_bar)
    assert len(outcomes) == 80  # `fan_out` also refuses a second outcome for a call
    assert failures(outcomes) == {0: "client_error:RuntimeError"}
    assert len(rules.sent) == 80


def test_a_request_that_cannot_be_built_is_a_client_error(monkeypatch):
    plain = PersistentCaller.start

    def start(self, body, may_send=None):
        if body == b"0":
            raise RuntimeError("synthetic")
        return plain(self, body, may_send)

    monkeypatch.setattr(PersistentCaller, "start", start)
    rules, outcomes, _, _ = fan_out(after=lambda d: warm_up(d, 80))
    assert failures(outcomes) == {0: "client_error:RuntimeError"} and outcomes[0].sent_at is None
    assert len(rules.sent) == 79


def test_a_stale_connection_costs_only_its_call_and_nothing_connects_to_send():
    rules, outcomes, took_ms, during = fan_out("stale", slot=3)
    assert took_ms < RETURNS_MS and during == []  # no TCP or TLS setup anywhere near kappa
    assert list(failures(outcomes).values()) == ["unsent_no_connection"]
    assert len(rules.sent) == 79


def test_a_connection_that_never_comes_up_delays_nothing():
    rules, outcomes, took_ms, during = fan_out("never connects", slot=0)
    assert took_ms < RETURNS_MS and during == []
    assert list(failures(outcomes).values()) == ["unsent_no_connection"]
    assert len(rules.sent) == 79


def test_the_dispatching_thread_touches_no_socket(monkeypatch):
    touched: list = []
    me = threading.current_thread()
    for owner, name in (
        (PersistentCaller, "warm"),
        (PersistentCaller, "ready"),
        (PersistentCaller, "start"),
        (PersistentCaller, "close"),
    ):
        plain = getattr(owner, name)

        def spy(self, *args, _plain=plain, _name=name):
            if threading.current_thread() is me:
                touched.append(_name)
            return _plain(self, *args)

        monkeypatch.setattr(owner, name, spy)
    fan_out()
    assert touched == []


def test_a_dropped_connection_is_rebuilt_by_the_next_warm_not_by_a_call():
    clock = SteadyClock()
    inbox = stream.Inbox(clock)
    connected: list = []
    peers: list = []

    def connect():
        peers.append(Peer())
        return PairConnection(peers[-1], connected)

    dispatcher = shadow.Dispatcher(
        lambda: PersistentCaller("k" * 20, clock, connect=connect), inbox, clock, workers=4
    )
    warm_up(dispatcher, 4)
    for peer in peers:
        peer.far.shutdown(socket.SHUT_RDWR)
    job = Job(PINNED_MODELS[0], 1, clock.now())
    dispatcher.dispatch(Rules(clock), [job])
    end = time.monotonic() + 10
    while not (items := inbox.drain(0.01, everything=True)):
        assert time.monotonic() < end
    assert items[0][3][1].failure == "unsent_no_connection" and len(connected) == 4
    warm_up(dispatcher, 4)  # the scheduled check before the next bar
    assert len(connected) == 8 and all(t is not threading.current_thread() for t in connected)
    dispatcher.stop()


def test_no_automatic_collection_during_a_session_and_scheduled_ones_between_snapshots():
    assert gc.isenabled()
    with pytest.raises(RuntimeError):
        with shadow.collector_paused():
            assert not gc.isenabled()
            raise RuntimeError
    assert gc.isenabled() and not gc.get_freeze_count()
    start = SESSION.open - timedelta(minutes=65, seconds=7)
    events = shadow.collect_events(SESSION, start, SESSION.close)
    times = [at for at, action in events if action is gc.collect]
    assert len(times) == len(events) == 455
    assert timedelta() <= times[0] - start < timedelta(minutes=1)
    assert {b - a for a, b in zip(times, times[1:], strict=False)} == {timedelta(minutes=1)}
    for i in SESSION.eligible_bars():  # never within 20 s of a snapshot
        assert min(abs(at - SESSION.kappa(i)) for at in times) > timedelta(seconds=20)


def test_snapshot_to_last_send_under_recorded_rate_load(tmp_path, loopback):
    """The benchmark, one bar of it, in real time: the real stream, session and callers at
    1,150 quotes a second (the 99th percentile second of 2026-12-04) and the peak of 80
    calls. The budget covers snapshot done to last send; how late the driver wakes depends
    on the machine and is held by the test above. `python tests/dispatch_load.py` runs the
    full benchmark against kappa."""
    result = dispatch_load.run(tmp_path, bars=1, rate=1150, preroll_s=4)
    print(json.dumps(result, default=str))
    assert result["price_calls"] == 80 and not result["internal_errors"], result
    assert result["written_without_blocking"] == 80, result
    assert result["unsent"] == 0, result
    assert result["snapshot_to_last_send_ms"]["max"] < 50, result
