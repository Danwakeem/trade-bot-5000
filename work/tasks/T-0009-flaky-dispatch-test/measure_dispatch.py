"""Real-clock send offsets after kappa for a production-sized bar close (T-0009).

    uv run --locked python work/tasks/T-0009-flaky-dispatch-test/measure_dispatch.py BARS

10 symbols x 4 models x (no-news, news) = 80 price calls through the real runner, drive
loop, Dispatcher, PersistentCaller and classifier pool. Only the network is fake: requests
go into a local socket pair. No keys, nothing outside a temporary directory is written.
"""

import http.client
import json
import multiprocessing
import socket
import sys
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]

from plan_helpers import World, identity, ms, news_reply  # noqa: E402
from test_findings_round2 import session_with_kappa_at, with_up  # noqa: E402

from tradebot import shadow, stream  # noqa: E402
from tradebot.clock import SteadyClock  # noqa: E402
from tradebot.decision import PINNED_MODELS, PersistentCaller, classify  # noqa: E402
from tradebot.news import SYMBOLS  # noqa: E402


class LocalConnection(http.client.HTTPConnection):
    """Real request formatting and a real socket write; the reply never comes."""

    def connect(self):
        self.sock, self.peer = socket.socketpair()
        self.peer.setblocking(False)

    def getresponse(self):
        time.sleep(0.3)
        raise ConnectionResetError


def burn(stop):
    while not stop.is_set():
        sum(range(10_000))


def receive(stop, inbox):
    """Stand-in for the stream thread: parse a frame and take the inbox lock, ~2,000/s."""
    frame = json.dumps([{"T": "q", "S": "AAPL", "bp": 100.0, "ap": 100.02, "bs": 1, "as": 1}] * 5)
    while not stop.is_set():
        json.loads(frame)
        with inbox.lock:
            pass
        time.sleep(0.0005)


def keep_classifying(stop, pool):
    body = with_up("3e-262144", "7e-262143", "9e-131072")
    model = PINNED_MODELS[0]
    pending = []
    while not stop.is_set():
        pending = [f for f in pending if not f.done()]
        while len(pending) < 32:
            pending.append(pool._pool.submit(classify, "price", 200, body, identity(model)))
        time.sleep(0.001)


def one_bar(root, pool, busy):
    """Offsets after kappa, in ms, at which the 80 workers reached their send check."""
    clock = SteadyClock()
    kappa = clock.now() + timedelta(seconds=6)
    session = session_with_kappa_at(kappa)
    world = World(root, symbols=SYMBOLS, session=session)
    runner = world.runner
    runner.on_news_connection(True, session.news_connect)
    headline_at = session.tau(30) - timedelta(seconds=30)
    world.headline(headline_at, symbols=SYMBOLS)
    for model in PINNED_MODELS:
        while world.judge(headline_at, model, news_reply(model)):
            pass
    for symbol in SYMBOLS:
        for j in range(31):
            world.bar(j, symbol)
        for k in range(500, 0, -1):
            world.quote(session.tau(30) - ms(10 * k), symbol=symbol)
    runner._clock = clock
    inbox = stream.Inbox(clock)
    offsets = []
    may_send = runner.may_send

    def recording(job, at):
        offsets.append((at - kappa) / ms(1))
        return may_send(job, at)

    runner.may_send = recording
    dispatcher = shadow.Dispatcher(
        lambda: PersistentCaller("k" * 20, clock, connect=lambda: LocalConnection("localhost")),
        inbox,
        clock,
        classifier=pool,
    )
    stop = threading.Event()
    helpers = [threading.Thread(target=receive, args=(stop, inbox))] if busy else []
    if busy:
        helpers.append(threading.Thread(target=keep_classifying, args=(stop, pool)))
    events = [
        (kappa - timedelta(seconds=2), dispatcher.warm),
        (kappa - timedelta(seconds=1), lambda: [h.start() for h in helpers]),
        (kappa, lambda: dispatcher.dispatch(runner, runner.snapshot(30))),
        (kappa + ms(600), lambda: None),
    ]
    assert clock.now() < kappa - timedelta(seconds=2), "setup overran"
    shadow.drive(events, runner, inbox, clock)
    stop.set()
    for helper in helpers:
        helper.join()
    dispatcher.stop()
    shadow.process(runner, inbox.drain(everything=True))
    runner.join_commits()
    world.log.close()
    assert len(offsets) == 80, len(offsets)
    return sorted(offsets)


def summary(name, bars):
    every = sorted(x for bar in bars for x in bar)
    at = lambda q: every[min(len(every) - 1, int(q * len(every)))]  # noqa: E731
    first = sorted(bar[0] for bar in bars)
    last = sorted(bar[-1] for bar in bars)
    print(
        f"{name}: bars={len(bars)} sends={len(every)} p50={at(0.5):.1f} p90={at(0.9):.1f} "
        f"p99={at(0.99):.1f} max={every[-1]:.1f} ms; "
        f"first send median={first[len(first) // 2]:.1f}; "
        f"last send per bar median={last[len(last) // 2]:.1f} min={last[0]:.1f}; "
        f"sends over 100 ms={sum(x > 100 for x in every)}",
        flush=True,
    )


def main(count):
    pool = shadow.Classifier()
    try:
        for name, busy, burners in (
            ("as the host is now", False, 0),
            ("classifier and receive thread busy", True, 0),
            ("same, plus one CPU burner per core", True, multiprocessing.cpu_count()),
        ):
            stop = multiprocessing.Event()
            others = [multiprocessing.Process(target=burn, args=(stop,)) for _ in range(burners)]
            for p in others:
                p.start()
            try:
                bars = []
                for _ in range(count):
                    with tempfile.TemporaryDirectory() as root:
                        bars.append(one_bar(Path(root).resolve(), pool, busy))
                summary(name, bars)
            finally:
                stop.set()
                for p in others:
                    p.join()
    finally:
        pool.close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10)
