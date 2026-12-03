"""Alpaca's live streams through alpaca-py, keeping what the plan needs from them.

alpaca-py hides the subscription acknowledgement, errors and disconnects, drops
nanoseconds and stamps no receipt time, so `Recording*` override a few of its internals
(alpaca-py is pinned to 0.45.0 for this): every raw frame and every closed socket goes
into the `Inbox`, stamped when it was read. Reconnecting stays alpaca-py's.

Only market-data hosts are contacted. There is no trading stream here.
"""

import asyncio
import json
import logging
import socket
import struct
import threading
from collections.abc import Callable, Sequence
from datetime import datetime

import websockets
from alpaca.data.live.news import NewsDataStream
from alpaca.data.live.stock import StockDataStream

from tradebot import store
from tradebot.alpaca_data import decimal_field, parse_json, size_field
from tradebot.clock import Clock

TEST_STREAM_URL = "wss://stream.data.alpaca.markets/v2/test"  # fake symbol FAKEPACA
_PING = {"ping_interval": 10, "ping_timeout": 10, "max_queue": 4096}


def quiet_libraries() -> None:
    """These libraries log server text and whole frames (the auth message included, at
    DEBUG). Nothing of theirs is logged at all; what matters is recorded as events."""
    for name in ("websockets", "urllib3", "alpaca", "requests"):
        logger = logging.getLogger(name)
        logger.handlers = [logging.NullHandler()]
        logger.propagate = False
        logger.setLevel(logging.CRITICAL + 1)


class Inbox:
    """Everything that arrives, with its receipt time.

    The stamp is taken under the lock, and `drain` hands out only instants that are OVER
    (stamp strictly before now): so every item of one receipt time is handed out together,
    and can be ordered by dispatch order (plan step 1), and once `drain` has run after
    time T nothing stamped at or before T can still appear. Call results are stamped and
    put under the same `lock` by the caller.
    """

    def __init__(self, clock: Clock):
        self._clock = clock
        self._items: list[tuple] = []
        self.lock = threading.RLock()
        self._ready = threading.Condition(self.lock)

    def put(self, kind: str, source: str, payload=None, at: datetime | None = None) -> None:
        with self._ready:
            self._items.append((at or self._clock.now(), kind, source, payload))
            self._ready.notify()

    def drain(self, wait_s: float = 0, everything: bool = False) -> list[tuple]:
        """`everything` is for the end of a run, when nothing more can arrive."""
        with self._ready:
            if wait_s > 0:
                self._ready.wait(wait_s if not self._items else min(wait_s, 0.001))
            now = self._clock.now()
            ready = [x for x in self._items if everything or x[0] < now]
            self._items = [] if everything else [x for x in self._items if x[0] >= now]
        return ready


class _NoRedirect(websockets.connect):
    """The host that is connected to is the host that gets the keys: never follow."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


class _Recording:
    """Mixed in before an alpaca-py stream class (pinned: these are its internals).

    Frames are JSON text, not msgpack, so that prices keep every digit (C5). The server's
    error text is never put in an exception: only its numeric code."""

    inbox: Inbox
    source: str

    async def _expect(self, wanted: str, what: str) -> None:
        reply = parse_json(await self._ws.recv())
        first = reply[0] if isinstance(reply, list) and reply else {}
        if first.get("T") == "success" and first.get("msg") == wanted:
            return
        try:
            code = int(first.get("code", 0))
        except (TypeError, ValueError, ArithmeticError):
            code = 0
        self.inbox.put("error", self.source, code)
        raise ValueError(f"{what} failed (code {code})")

    async def _connect(self) -> None:
        params = dict(self._websocket_params or {})
        self._ws = await _NoRedirect(self._endpoint, **params)
        try:
            await self._expect("connected", "connect")
        except ValueError:
            raise
        except Exception:
            raise ValueError("connect failed") from None

    async def _auth(self) -> None:
        try:
            message = {"action": "auth", "key": self._api_key, "secret": self._secret_key}
            await self._ws.send(json.dumps(message))
            await self._expect("authenticated", "authentication")
        except ValueError:
            raise
        except Exception:
            raise ValueError("authentication failed") from None

    async def _send_subscribe_msg(self) -> None:
        message: dict = {"action": "subscribe"}
        for channel, handlers in self._handlers.items():
            if handlers and channel not in ("cancelErrors", "corrections"):
                message[channel] = list(handlers)
        await self._ws.send(json.dumps(message))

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
        quiet_libraries()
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


def decode(payload) -> list:
    """A JSON text frame, or an already decoded list of messages (smoke replay, tests)."""
    return parse_json(payload) if isinstance(payload, str | bytes) else payload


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
                sizes = (size_field(message.get("bs")), size_field(message.get("as")))
                if None in sizes:
                    runner.event("invalid_record", f"{source} quote size", received)
                else:
                    runner.on_quote(
                        message["S"],
                        store.parse_ns(message["t"]),
                        decimal_field(message["bp"]),
                        decimal_field(message["ap"]),
                        sizes,
                        received,
                    )
            elif kind == "b":
                o, h, low, c, vw = (decimal_field(message[k]) for k in ("o", "h", "l", "c", "vw"))
                volume = size_field(message.get("v"))
                if volume is None:
                    runner.event("invalid_record", f"{source} bar volume", received)
                else:
                    values = (o, h, low, c, volume, vw)
                    ns = store.parse_ns(message["t"])
                    runner.on_bar(message["S"], ns, values, received)
            elif kind == "n":
                runner.on_news(
                    str(message["id"]),
                    list(message.get("symbols") or ()),
                    message.get("headline") or "",
                    message.get("summary") or "",
                    store.parse_ns(message["created_at"]),
                    store.parse_ns(message["updated_at"]),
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
