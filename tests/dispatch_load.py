"""Reproduces the recorder's load around a snapshot and measures the send offsets (T-0013).

The real path runs in this process: `shadow.run_session`, the recording alpaca-py stream,
`PersistentCaller` over TLS. Two child processes stand in for the outside world: a
websocket that delivers quote and bar frames when they are due, and a TLS server that
answers each price call. Nothing leaves the machine and no key is used.

    uv run --locked python tests/dispatch_load.py --recorded DIR --bars 20 --scale 2

`DIR` is a COPY of `data/shadow/recorded/date=<D>`: its quotes are replayed with their
recorded receipt times, so the frames, rate and bursts are those of that session. Without
`--recorded` the load is synthetic. `--scale N` delivers every quote N times. Every symbol
is made a news bar, so each snapshot has the peak of 80 price calls.

It prints counts and timings only, and exits 1 if any call is unsent or sent more than
`--budget-ms` after kappa. The recorder runs under launchd, which fires timers up to 150 ms
late: a run from a terminal does NOT show that, so judge a change by running this as a
launchd job with ProcessType Standard.
"""

import argparse
import asyncio
import gc
import json
import multiprocessing
import ssl
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPSConnection
from pathlib import Path

from plan_helpers import earlier, permit, price_reply

from tradebot import shadow, store, stream
from tradebot.alpaca_data import parse_calendar
from tradebot.clock import SteadyClock
from tradebot.decision import PINNED_MODELS, PersistentCaller
from tradebot.news import SYMBOLS, UsableJudgment
from tradebot.runner import SessionRunner
from tradebot.shadowlog import ShadowLog

PREROLL_S = 125  # quotes are kept for 120 s: the heap is at its steady size by then
LEAD_S = 4  # real time to connect before the first frame
BUDGET_MS = 60  # latest send after kappa the benchmark accepts; the plan's limit is 100


def session_of(day: date):
    return parse_calendar([{"date": day.isoformat(), "open": "09:30", "close": "16:00"}])[0]


def _rfc(ns: int) -> str:
    at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=ns // 1000)
    return f"{at:%Y-%m-%dT%H:%M:%S}.{ns % 1_000_000_000:09d}Z"


def _quote(symbol, ns, bid, ask, bs, az) -> str:
    return f'{{"T":"q","S":"{symbol}","t":"{_rfc(ns)}","bp":{bid},"ap":{ask},"bs":{bs},"as":{az}}}'


def _bar(symbol, ns, o, h, low, c, v, vw) -> str:
    return (
        f'{{"T":"b","S":"{symbol}","t":"{_rfc(ns)}","o":{o},"h":{h},"l":{low},"c":{c},'
        f'"v":{v},"vw":{vw}}}'
    )


def history(session, first_bar: int) -> list[tuple[float, str]]:
    """Invented bars 0..first_bar-1, due at once."""
    open_ns = store.to_ns(session.open)
    messages = []
    for j in range(first_bar):
        price = f"{100 + (j % 7) * 0.01:.2f}"
        for symbol in SYMBOLS:
            ns = open_ns + j * 60_000_000_000
            messages.append(_bar(symbol, ns, price, price, price, price, 100, price))
    return [(0.0, "[" + ",".join(messages) + "]")]


def synthetic_frames(session, start: datetime, end: datetime, rate: int) -> list:
    """`(seconds since start, frame)`: `rate` quotes a second in frames of 4, bars at tau."""
    frames = []
    start_ns = store.to_ns(start)
    total = int((end - start).total_seconds() * rate / 4)
    for n in range(total):
        offset = n * 4 / rate
        ns = start_ns + int(offset * 1e9) - 30_000_000
        quotes = [_quote(SYMBOLS[(n + k) % 10], ns + k, "100.01", "100.03", 1, 2) for k in range(4)]
        frames.append((offset, "[" + ",".join(quotes) + "]"))
    open_ns = store.to_ns(session.open)
    for j in range(390):
        offset = (store.to_ns(session.tau(j)) - start_ns) / 1e9 + 0.2
        if 0 <= offset <= (end - start).total_seconds():
            ns = open_ns + j * 60_000_000_000
            bars = [_bar(s, ns, 100, 100, 100, 100, 100, 100) for s in SYMBOLS]
            frames.append((offset, "[" + ",".join(bars) + "]"))
    return sorted(frames)


def recorded_frames(directory: Path, start: datetime, end: datetime) -> list:
    """Rows with one receipt time came in one frame."""
    import duckdb

    start_ns, end_ns = store.to_ns(start), store.to_ns(end)
    grouped: dict[int, list[str]] = {}
    db = duckdb.connect()
    for kind, make, columns in (
        ("quotes", _quote, "bid, ask, bid_size, ask_size"),
        ("bars", _bar, "open, high, low, close, volume, vwap"),
    ):
        rows = db.execute(
            f"SELECT epoch_us(received_at) * 1000, symbol, ts_ns, {columns} FROM "
            f"read_parquet('{directory}/{kind}/*.parquet') WHERE epoch_us(received_at) * 1000 "
            f"BETWEEN {start_ns} AND {end_ns}"
        ).fetchall()
        for received, *row in rows:
            grouped.setdefault(received, []).append(make(*row))
    return [((r - start_ns) / 1e9, "[" + ",".join(m) + "]") for r, m in sorted(grouped.items())]


def _market(frames_of, scale: int, ready, begin) -> None:
    """The websocket process. `begin` receives the wall time of frame offset 0."""
    import websockets

    function, arguments = frames_of
    session, first_bar = arguments[0], arguments[1]
    frames = history(session, first_bar) + function(*arguments[2:])
    if scale > 1:
        frames = [(o, f[:-1] + ("," + f[1:-1]) * (scale - 1) + "]") for o, f in frames]

    async def serve(socket):
        await socket.send('[{"T":"success","msg":"connected"}]')
        await socket.recv()
        await socket.send('[{"T":"success","msg":"authenticated"}]')
        await socket.recv()
        await socket.send('[{"T":"subscription"}]')
        for offset, frame in frames:
            wait = zero + offset - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            await socket.send(frame)
        await socket.wait_closed()

    async def main():
        async with websockets.serve(serve, "127.0.0.1", 0, max_queue=None) as server:
            ready.send(server.sockets[0].getsockname()[1])
            await asyncio.Future()

    ready.send(sum(f.count('"T":"q"') for _, f in frames))
    zero = begin.recv()
    asyncio.run(main())


def _decisions(certificate: str, key: str, ready, think_s: float) -> None:
    """The TLS decision server process: one reply per request, after `think_s`."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    context.maximum_version = ssl.TLSVersion.TLSv1_2  # what openrouter.ai negotiates
    replies = {m: price_reply(m) for m in PINNED_MODELS}

    async def serve(reader, writer):
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                length = int(head.split(b"Content-Length: ")[1].split(b"\r\n")[0])
                model = json.loads(await reader.readexactly(length))["model"]
                await asyncio.sleep(think_s)
                body = replies[model]
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            writer.close()

    async def main():
        server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=context, backlog=512)
        ready.send(server.sockets[0].getsockname()[1])
        async with server:
            await server.serve_forever()

    asyncio.run(main())


def _certificate(folder: Path) -> tuple[str, str]:
    certificate, key = str(folder / "cert.pem"), str(folder / "key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        + ["-subj", "/CN=localhost", "-keyout", key, "-out", certificate],
        check=True,
        capture_output=True,
    )
    return certificate, key


def run(
    folder: Path,
    bars: int,
    recorded: Path | None = None,
    rate: int = 1000,
    scale: int = 1,
    first_bar: int = 60,
    preroll_s: float = PREROLL_S,
    think_s: float = 0.3,
) -> dict:
    """Run `bars` consecutive snapshots from `first_bar` in real time and measure them."""
    day = date(2026, 12, 7)
    if recorded:
        day = date.fromisoformat(recorded.name.removeprefix("date="))
    session = session_of(day)
    indexes = list(range(first_bar, first_bar + bars))
    start = session.kappa(first_bar) - timedelta(seconds=preroll_s)
    end = session.kappa(indexes[-1]) + shadow.FINALIZE_AFTER + timedelta(seconds=1)
    if recorded:
        frames_of = (recorded_frames, (session, first_bar, recorded, start, end))
    else:
        frames_of = (synthetic_frames, (session, first_bar, session, start, end, rate))

    spawn = multiprocessing.get_context("spawn")
    certificate, key = _certificate(folder)
    (here, there), (clock_in, clock_out) = spawn.Pipe(), spawn.Pipe(duplex=False)
    market = spawn.Process(target=_market, args=(frames_of, scale, there, clock_in), daemon=True)
    market.start()
    quotes = here.recv()
    (tls_here, tls_there) = spawn.Pipe()
    server = spawn.Process(
        target=_decisions, args=(certificate, key, tls_there, think_s), daemon=True
    )
    server.start()
    tls_port = tls_here.recv()

    zero = time.time() + LEAD_S
    clock_out.send(zero)
    ws_port = here.recv()
    offset = datetime.fromtimestamp(zero, UTC) - start
    clock = SteadyClock(wall=lambda: datetime.now(UTC) - offset)

    context = ssl.create_default_context(cafile=certificate)
    context.check_hostname = False
    connect = lambda: HTTPSConnection("127.0.0.1", tls_port, timeout=1, context=context)  # noqa: E731

    url = f"ws://127.0.0.1:{ws_port}"

    def streams(inbox, runner):
        # news bars for every symbol and model: the peak of 80 price calls
        for model in PINNED_MODELS:
            runner._judgments[model] += [
                UsableJudgment(
                    str(n),
                    symbol,
                    session.kappa(i - 1),
                    session.kappa(i - 1),
                    True,
                    "positive",
                )
                for n, (symbol, i) in enumerate((s, i) for s in SYMBOLS for i in indexes)
            ]
        connection = stream.stock_stream("none", "none", SYMBOLS, inbox, url=url)
        return [(clock.now(), connection.start)], connection.stop

    arm = permit(folder)
    pauses = []
    began = [0.0]

    def watch(phase, info):
        if phase == "start":
            began[0] = time.perf_counter()
        else:
            pauses.append(
                (info["generation"], (time.perf_counter() - began[0]) * 1000, clock.now())
            )

    stages: list[dict] = []
    take = SessionRunner.snapshot

    def timed(self, i):

        def since():
            return round((self._clock.now() - session.kappa(i)).total_seconds() * 1000, 1)

        row = {"i": i, "enter": since()}
        cpu = time.thread_time()
        jobs = take(self, i)
        row |= {"snapshot_done": since(), "cpu": round((time.thread_time() - cpu) * 1000, 1)}
        stages.append(row)
        return jobs

    SessionRunner.snapshot = timed
    written: list = []
    start_request = PersistentCaller.start

    def counted(self, *args, **kwargs):
        out = start_request(self, *args, **kwargs)
        written.append(not isinstance(out, str))
        return out

    PersistentCaller.start = counted
    gc.callbacks.append(watch)
    try:
        runner = shadow.run_session(
            arm,
            session,
            [session],
            {s: earlier() for s in SYMBOLS},
            "unused-key",
            clock,
            indexes,
            list(SYMBOLS),
            streams,
            make_caller=lambda: PersistentCaller("unused-key", clock, connect),
            end=end,
        )
    finally:
        gc.callbacks.remove(watch)
        SessionRunner.snapshot = take
        PersistentCaller.start = start_request
        market.kill()
        server.kill()
        market.join()
        server.join()
    result = measure(arm, runner, session, indexes, pauses, quotes)
    last = result.pop("last_send_ms")
    result["snapshot_to_last_send_ms"] = _stats(
        [last[row["i"]] - row["snapshot_done"] for row in stages if row["i"] in last]
    )
    return result | {
        "stages": stages,
        "written_without_blocking": sum(written),
        # every case snapshotted, and 4 models x 2 variants for each decidable one
        "cases_missing": len(SYMBOLS) * len(indexes) - runner.counts["cases"],
        "expected_price_calls": 8 * runner.counts["decidable"],
    }


def _stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "median": round(statistics.median(ordered), 1),
        "p99": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))], 1),
        "max": round(ordered[-1], 1),
    }


def measure(arm, runner, session, indexes, pauses, quotes) -> dict:
    log = ShadowLog(arm)
    naive = {i: session.kappa(i).astimezone(UTC).replace(tzinfo=None) for i in indexes}
    after = lambda at, i: (at - naive[i]).total_seconds() * 1000  # noqa: E731
    calls = log.rows("SELECT i, sent_at, reason FROM calls WHERE kind = 'price'")
    commits = log.rows("SELECT i, committed_at FROM snapshot_commits")
    log.close()
    sends = [after(c["sent_at"], c["i"]) for c in calls if c["sent_at"]]
    kappas = [session.kappa(i) for i in indexes]
    near = [
        ms
        for _, ms, at in pauses
        if any(timedelta(0) <= at - k <= timedelta(milliseconds=150) for k in kappas)
    ]
    session_start = session.kappa(indexes[0]) - timedelta(seconds=PREROLL_S)
    full = [ms for gen, ms, at in pauses if gen == 2 and at > session_start]
    reasons: dict = {}
    for call in calls:
        reasons[call["reason"] or "used"] = reasons.get(call["reason"] or "used", 0) + 1
    after_kappa = [
        round(min((at - k).total_seconds() for k in kappas if at >= k), 2)
        for gen, _, at in pauses
        if gen == 2 and at >= kappas[0]
    ]
    last_send = {
        i: max(after(c["sent_at"], i) for c in calls if c["i"] == i and c["sent_at"])
        for i in indexes
        if any(c["i"] == i and c["sent_at"] for c in calls)
    }
    return {
        "last_send_ms": last_send,
        "gc_full_seconds_after_kappa": after_kappa,
        "bars": len(indexes),
        "quotes": quotes,
        "price_calls": len(calls),
        "reasons": reasons,
        "unsent": sum(not c["sent_at"] for c in calls),
        "send_ms": _stats(sends),
        "worst_send_per_bar_ms": _stats(list(last_send.values())),
        "commit_ms": _stats([after(c["committed_at"], c["i"]) for c in commits]),
        "gc_full_ms": _stats(full),
        "gc_ms_in_send_window": _stats(near),
        "internal_errors": {k: v for k, v in runner.counts.items() if k.startswith("internal")},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recorded", type=Path, help="a COPY of recorded/date=<D>")
    parser.add_argument("--bars", type=int, default=10)
    parser.add_argument("--first-bar", type=int, default=60)
    parser.add_argument("--rate", type=int, default=1000, help="synthetic quotes a second")
    parser.add_argument("--scale", type=int, default=1)
    parser.add_argument(
        "--budget-ms", type=float, default=BUDGET_MS, help="fail if a send is later than this"
    )
    args = parser.parse_args()
    redirect = Path(args.recorded) if args.recorded else None
    if redirect:
        assert "/data/shadow" not in str(redirect.resolve()), "replay a copy, never the live data"
    with tempfile.TemporaryDirectory() as folder:
        result = run(Path(folder), args.bars, redirect, args.rate, args.scale, args.first_bar)
    for name, value in result.items():
        print(f"{name}: {value}")
    worst = result["send_ms"].get("max", float("inf"))
    calls, expected = result["price_calls"], result["expected_price_calls"]
    complete = not result["cases_missing"] and calls == expected > 0
    ok = complete and not result["unsent"] and worst <= args.budget_ms
    print(f"{'PASS' if ok else 'FAIL'}: unsent {result['unsent']}, worst send {worst} ms "
          f"after kappa (budget {args.budget_ms} ms)")  # fmt: skip
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
