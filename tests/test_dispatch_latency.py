"""T-0013: price calls leave on time. The first live session lost whole bars because the
driver slept on one timer up to kappa, and macOS under launchd fires those up to 150 ms
late unless a frame happens to wake it."""

import gc
import json
import socket
import threading
from datetime import timedelta

import dispatch_load
import pytest
from plan_helpers import SESSION, ms

from tradebot import shadow, stream
from tradebot.clock import SimulatedClock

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


class Job:
    kind, model = "price", "m"

    def __init__(self, n):
        self.body, self.n = str(n).encode(), n


class Runner:
    def send_lock(self, job):
        return None

    def may_send(self, job, at):
        return None


def test_every_request_is_written_before_any_answer_is_awaited():
    log: list = []
    done = threading.Semaphore(0)

    class Caller:
        made = 0

        def __init__(self):
            self.n, Caller.made = Caller.made, Caller.made + 1

        def ready(self):
            return self.n != 2  # caller 2 needs a handshake

        def warm(self):
            pass

        def close(self):
            pass

        def begin(self, body, **kwargs):
            log.append(("write", int(body), threading.current_thread()))

            def receive():
                log.append(("read", int(body), threading.current_thread()))
                done.release()

            return receive

        def call(self, body, **kwargs):
            log.append(("call", int(body), threading.current_thread()))
            done.release()

    clock = SimulatedClock(SESSION.open)
    dispatcher = shadow.Dispatcher(Caller, stream.Inbox(clock), clock, workers=4)
    dispatcher.dispatch(Runner(), [Job(n) for n in range(6)])  # 4 and 5 share callers 0, 1
    for _ in range(6):
        assert done.acquire(timeout=10)
    dispatcher.stop()
    me = threading.current_thread()
    writes = [(n, thread) for what, n, thread in log if what == "write"]
    assert writes == [(0, me), (1, me), (3, me)]  # in the given order, here
    assert [what for what, _, _ in log[:3]] == ["write"] * 3  # before any worker woke
    assert sorted((what, n) for what, n, thread in log if thread is not me) == [
        ("call", 2),  # a handshake never holds up the others
        ("call", 4),  # its caller already has a request in flight
        ("call", 5),
        ("read", 0),
        ("read", 1),
        ("read", 3),
    ]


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
    assert result["written_by_driver"] == "80/80", result
    assert result["unsent"] == 0, result
    assert result["snapshot_to_last_send_ms"]["max"] < 50, result
