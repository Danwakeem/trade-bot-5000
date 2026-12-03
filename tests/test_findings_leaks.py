"""Planted synthetic keys, down every path that could echo them. Then scan everything."""

import asyncio
import json
import logging
import threading
from datetime import date

import duckdb
import pytest
import requests
import websockets
from plan_helpers import JEV, SESSION, World, identity, ms, news_reply, outcome, price_reply

from tradebot import redact, shadow, store, stream
from tradebot.alpaca_data import AlpacaData, DownloadError
from tradebot.clock import SimulatedClock
from tradebot.download import Unit, download
from tradebot.market import DUCKDB_CONFIG

KEY_ID = "PKSYNTHKEYID00112233"
SECRET = "synthSECRETvalue9876543210abcdefQRSTUVWX"
ROUTER = "sk-or-v1-synthrouter00ffee11dd22cc33bb44"
ALL = (KEY_ID, SECRET, ROUTER)
ECHO = f"denied key={KEY_ID} secret={SECRET} auth=Bearer {ROUTER} half={SECRET[7:21]}"


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", KEY_ID)
    monkeypatch.setenv("APCA_API_SECRET_KEY", SECRET)
    monkeypatch.setenv("OPENROUTER_API_KEY", ROUTER)


def clean(text: str, where: str = "") -> None:
    for secret in ALL:
        for start in range(len(secret) - 7):
            assert secret[start : start + 8] not in text, where


def scan(root) -> None:
    """Raw bytes, and every value decoded from Parquet and DuckDB."""
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        clean(path.read_bytes().decode("latin-1"), str(path))
        with duckdb.connect(config=DUCKDB_CONFIG) as db:
            if path.suffix == ".parquet":
                clean(str(db.execute("SELECT * FROM read_parquet(?)", [str(path)]).fetchall()))
        if path.suffix == ".duckdb":
            with duckdb.connect(str(path), config=DUCKDB_CONFIG) as db:
                for (table,) in db.execute("SHOW TABLES").fetchall():
                    clean(str(db.execute(f"SELECT * FROM {table}").fetchall()), table)


def test_scrub_removes_whole_keys_and_fragments():
    out = redact.scrub(ECHO)
    clean(out)
    assert out.startswith("denied key=[redacted]")
    assert redact.scrub("nothing here") == "nothing here"
    nested = redact.scrub_value({ECHO: [ECHO, (ECHO, 1)]})
    clean(str(nested))


class FakeSocket:
    """A server that echoes credentials wherever it can."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    async def send(self, message):
        self.sent.append(message)

    async def recv(self):
        reply = self.replies.pop(0) if self.replies else None
        if reply is None:
            raise websockets.ConnectionClosedError(websockets.frames.Close(1008, ECHO[:120]), None)
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def close(self):
        pass


def message(kind, **extra):
    return json.dumps([{"T": kind} | extra])


HELLO = message("success", msg="connected")
AUTHED = message("success", msg="authenticated")
SERVER_FAILURES = {
    "at_connect": [message("error", code=402, msg=ECHO)],
    "at_auth": [HELLO, message("error", code=402, msg=ECHO)],
    "odd_auth_reply": [HELLO, message(ECHO, msg=ECHO, code=ECHO)],
    "not_json": [HELLO, ECHO],
    "close_reason_at_auth": [HELLO, None],
    "close_reason_while_streaming": [HELLO, AUTHED, None],
    "oserror": [HELLO, OSError(ECHO)],
    "runtime": [HELLO, AUTHED, RuntimeError(ECHO)],
}


@pytest.mark.parametrize("failure", SERVER_FAILURES)
@pytest.mark.parametrize("kind", ["news", "stocks"])
def test_the_real_alpaca_stream_loop_never_prints_server_text(
    monkeypatch, caplog, capfd, failure, kind
):
    caplog.set_level(logging.DEBUG)
    inbox = stream.Inbox(SimulatedClock())
    sockets = []

    async def connect(*args, **kwargs):
        sockets.append(FakeSocket(SERVER_FAILURES[failure]))
        return sockets[-1]

    monkeypatch.setattr(stream, "_NoRedirect", connect)
    if kind == "news":
        subject = stream.news_stream(KEY_ID, SECRET, inbox)
    else:
        subject = stream.stock_stream(KEY_ID, SECRET, ["AAPL"], inbox)
    client = subject._client
    client._reconnect_min_backoff = client._reconnect_max_backoff = 0.01

    async def run():
        task = asyncio.create_task(client._run_forever())
        for _ in range(200):
            await asyncio.sleep(0.005)
            if len(sockets) >= 2:
                break
        client.stop()
        await asyncio.wait_for(task, 5)

    with redact.guard():
        asyncio.run(run())
    captured = capfd.readouterr()
    clean(caplog.text + captured.out + captured.err)
    items = inbox.drain(everything=True)
    clean(repr([i for i in items if i[1] != "frame"]))
    assert sockets
    # the key was only ever sent in the auth message
    for socket in sockets:
        for sent in socket.sent[1:]:
            clean(sent)


def test_websocket_redirects_are_never_followed():
    from websockets.datastructures import Headers
    from websockets.exceptions import InvalidStatus
    from websockets.http11 import Response

    for status in (300, 301, 302, 303, 307, 308):
        headers = Headers({"Location": "wss://api.alpaca.markets/"})
        error = InvalidStatus(Response(status, "x", headers))
        connect = stream._NoRedirect("wss://stream.data.alpaca.markets/v1beta1/news")
        assert connect.process_redirect(error) is error


@pytest.mark.parametrize("status", [None, 400, 401, 403, 429, 500])
def test_rest_errors_carry_no_response_or_header_text(status, capfd):
    source = AlpacaData(sleep=lambda s: None)

    class Adapter(requests.adapters.BaseAdapter):
        def send(self, request, **kwargs):
            if status is None:
                raise requests.ConnectionError(f"{ECHO} {dict(request.headers)}")
            response = requests.Response()
            response.status_code, response._content = status, ECHO.encode()
            response.request, response.url = request, request.url
            return response

        def close(self):
            pass

    for client in (source._data, source._news, source._paper):
        client._session.mount("https://", Adapter())
        client._retry_wait = 0
    with pytest.raises(DownloadError) as refused:
        list(source.pages("bars", {"symbols": "AAPL"}))
    clean(str(refused.value) + repr(refused.value) + repr(source))
    assert refused.value.__suppress_context__


def test_everything_printed_logged_or_raised_under_the_guard_is_scrubbed(capfd):
    with redact.guard():
        logging.basicConfig(force=True)
        import sys

        print(ECHO)
        print(ECHO, file=sys.stderr)
        log = logging.getLogger("anything")
        log.error("failed: %s %r", ECHO, {"Authorization": f"Bearer {ROUTER}"})
        try:
            raise RuntimeError(ECHO)
        except RuntimeError:
            log.exception("boom %s", ECHO)
        thread = threading.Thread(target=lambda: (_ for _ in ()).throw(ValueError(ECHO)))
        thread.start()
        thread.join()
        sys.excepthook(ValueError, ValueError(ECHO), None)
    logging.basicConfig(force=True)
    captured = capfd.readouterr()
    clean(captured.out + captured.err)
    assert "ValueError" in captured.err


def test_a_command_that_fails_with_the_key_in_its_message(monkeypatch, tmp_path, capfd):
    def boom(args):
        raise RuntimeError(ECHO)

    monkeypatch.setattr(shadow, "cmd_download", boom)
    code = shadow.main(
        ["--data", str(tmp_path), "download", "--start", "2026-10-01", "--end", "2026-10-01"]
    )
    captured = capfd.readouterr()
    clean(captured.out + captured.err)
    assert code == 1 and "RuntimeError" in captured.err


def test_echoed_keys_in_feed_and_model_text_never_reach_disk_or_a_model(tmp_path, capfd):
    world = World(tmp_path)
    world.connect_news()
    at = SESSION.tau(60) - ms(200_000)
    world.headline(at, article=f"1-{SECRET}", text=f"Synthetic {ECHO}")
    job = world.judge(at, body=news_reply(JEV))
    clean(job.body.decode())
    world.market(60)
    jobs = world.snapshot(60)
    served, provider = identity(JEV)
    replies = [
        price_reply(served=KEY_ID, provider=SECRET),
        price_reply(error=ECHO),
        ECHO.encode(),
        price_reply(extra=ECHO),
    ]
    for job, body in zip(jobs, replies, strict=False):
        world.runner.on_result(job, outcome(job, body))
    world.runner.event("bad", ECHO)
    stream.feed(world.runner, "news", json.dumps([{"T": "error", "msg": ECHO, "code": 1}]), at)
    stream.feed(world.runner, "news", ECHO, at)
    world.runner.finalize(60)
    world.recorder.flush()
    store.write_json(world.permit, world.permit.paths.shadow / "x.json", {ECHO: [ECHO]})
    world.log.close()
    captured = capfd.readouterr()
    clean(captured.out + captured.err)
    assert list(world.permit.paths.shadow.rglob("*.parquet"))
    scan(tmp_path)


def test_downloaded_headlines_are_scrubbed(tmp_path):
    from tradebot.gate import authorize

    p = authorize(tmp_path, smoke=False)
    item = {"id": 1, "headline": ECHO, "summary": ECHO,
            "created_at": "2026-10-15T10:00:00Z", "updated_at": "2026-10-15T10:00:00Z"}  # fmt: skip

    class Pages:
        def pages(self, *_):
            yield [item]

    download([Unit("news", "", "AAPL", date(2026, 10, 15))], Pages(), p, report=str)
    scan(tmp_path)
