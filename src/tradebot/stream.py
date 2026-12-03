"""Alpaca's live streams through alpaca-py, keeping what the plan needs from them.

alpaca-py hides the subscription acknowledgement, errors and disconnects, drops
nanoseconds and stamps no receipt time, so `Recording*` override a few of its internals
(alpaca-py is pinned to 0.45.0 for this): every raw frame and every closed socket goes
into the `Inbox`, stamped when it was read. Reconnecting stays alpaca-py's.

Only market-data hosts are contacted. There is no trading stream here.
"""

import asyncio
import logging
import socket
import struct
import threading
from collections.abc import Callable, Sequence
from datetime import datetime

import msgpack
from alpaca.data.live.news import NewsDataStream
from alpaca.data.live.stock import StockDataStream

from tradebot import store
from tradebot.clock import Clock

TEST_STREAM_URL = "wss://stream.data.alpaca.markets/v2/test"  # fake symbol FAKEPACA
_PING = {"ping_interval": 10, "ping_timeout": 10, "max_queue": 4096}


def quiet_libraries() -> None:
    """websockets logs whole frames, auth message included, at DEBUG. Never allow that."""
    for name in ("websockets", "urllib3", "alpaca"):
        logging.getLogger(name).setLevel(logging.WARNING)


class Inbox:
    """Everything that arrives, in order, with its receipt time.

    The stamp is taken under the lock, so once `drain` has run at time T, nothing stamped
    at or before T can still appear: a snapshot cannot miss data that was received.
    """

    def __init__(self, clock: Clock):
        self._clock = clock
        self._items: list[tuple] = []
        self._ready = threading.Condition()

    def put(self, kind: str, source: str, payload=None, at: datetime | None = None) -> None:
        with self._ready:
            self._items.append((at or self._clock.now(), kind, source, payload))
            self._ready.notify()

    def drain(self, wait_s: float = 0) -> list[tuple]:
        with self._ready:
            if not self._items and wait_s > 0:
                self._ready.wait(wait_s)
            items, self._items = self._items, []
        return items


class _Recording:
    """Mixed in before an alpaca-py stream class."""

    inbox: Inbox
    source: str

    async def _consume(self, run=None) -> bool:
        while True:
            if run is not None and run.stopping:
                await self.close()
                return False
            try:
                frame = await asyncio.wait_for(self._ws.recv(), 0.5)
            except TimeoutError:
                continue
            self.inbox.put("frame", self.source, frame)

    async def close(self) -> None:
        if self._ws is not None:
            self.inbox.put("lost", self.source)
        await super().close()


class RecordingStockStream(_Recording, StockDataStream):
    pass


class RecordingNewsStream(_Recording, NewsDataStream):
    pass


async def _ignore(_message) -> None:  # frames are taken before dispatch
    pass


class Stream:
    """One recording stream on its own thread."""

    def __init__(self, source: str, client, subscribe: Callable, inbox: Inbox):
        client.inbox, client.source = inbox, source
        self._client = client
        subscribe(client)
        self._thread = threading.Thread(target=client.run, daemon=True, name=f"{source}-stream")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._thread.is_alive():
            self._client.stop()
            self._thread.join(10)


def stock_stream(
    key: str, secret: str, symbols: Sequence[str], inbox: Inbox, url: str | None = None
) -> Stream:
    """IEX bars and quotes (plan §1.1)."""
    client = RecordingStockStream(
        key, secret, raw_data=True, websocket_params=dict(_PING), url_override=url
    )

    def subscribe(stream):
        stream.subscribe_bars(_ignore, *symbols)
        stream.subscribe_quotes(_ignore, *symbols)

    return Stream("stocks", client, subscribe, inbox)


def news_stream(key: str, secret: str, inbox: Inbox) -> Stream:
    client = RecordingNewsStream(key, secret, raw_data=True, websocket_params=dict(_PING))
    return Stream("news", client, lambda s: s.subscribe_news(_ignore, "*"), inbox)


def _ns(value) -> int:
    if isinstance(value, msgpack.Timestamp):
        return value.seconds * 1_000_000_000 + value.nanoseconds
    if isinstance(value, str):
        return store.parse_ns(value)
    raise ValueError("not a timestamp")


def decode(payload) -> list:
    """A msgpack frame, or an already decoded list of messages (smoke replay, tests)."""
    return msgpack.unpackb(payload) if isinstance(payload, bytes) else payload


def feed(runner, source: str, payload, received: datetime) -> None:
    """Hand one frame to the runner. A message that cannot be read is counted, not used."""
    try:
        messages = decode(payload)
        iter(messages)
    except Exception:
        runner.event("bad_frame", source, received)
        return
    for message in messages:
        try:
            kind = message["T"]
            if kind == "q":
                runner.on_quote(
                    message["S"],
                    _ns(message["t"]),
                    float(message["bp"]),
                    float(message["ap"]),
                    (float(message.get("bs", 0)), float(message.get("as", 0))),
                    received,
                )
            elif kind == "b":
                values = tuple(float(message[k]) for k in ("o", "h", "l", "c", "v", "vw"))
                runner.on_bar(message["S"], _ns(message["t"]), values, received)
            elif kind == "n":
                runner.on_news(
                    str(message["id"]),
                    list(message.get("symbols") or ()),
                    message.get("headline") or "",
                    message.get("summary") or "",
                    _ns(message["created_at"]),
                    _ns(message["updated_at"]),
                    received,
                )
            elif kind == "subscription":
                runner.event(f"{source}_subscribed", "", received)
                if source == "news":
                    runner.on_news_connection(True, received)
            elif kind == "error":
                runner.event(f"{source}_stream_error", str(int(message.get("code", 0))), received)
                if source == "news":
                    runner.on_news_connection(False, received)
        except Exception:
            runner.event("bad_message", source, received)


def sntp_offset_ms(host: str = "time.apple.com", timeout_s: float = 2) -> float | None:
    """Server time minus bot time (plan §0: offsets are logged). Logged, never applied."""
    import time

    epoch_delta = 2_208_988_800  # 1900 to 1970
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout_s)
            t0 = time.time()
            sock.sendto(b"\x1b" + 47 * b"\0", (host, 123))
            data = sock.recv(48)
            t3 = time.time()
        received, sent = struct.unpack("!II", data[32:40]), struct.unpack("!II", data[40:48])
        t1, t2 = (s - epoch_delta + f / 2**32 for s, f in (received, sent))
        return round(((t1 - t0) + (t2 - t3)) / 2 * 1000, 1)
    except (OSError, struct.error):
        return None
