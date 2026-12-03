"""The streams, the driver's timing, and one whole session with real threads and fake calls."""

import ast
import asyncio
import json
from datetime import UTC, timedelta
from pathlib import Path

import msgpack
import pytest
from plan_helpers import SESSION, World, earlier, identity, ms, news_reply, pins, price_reply

from tradebot import decision, shadow, store, stream
from tradebot.alpaca_data import Session
from tradebot.clock import SimulatedClock, SystemClock
from tradebot.decision import PINNED_MODELS, CallOutcome
from tradebot.download import Unit
from tradebot.gate import GateError, open_paths
from tradebot.market import ET
from tradebot.runner import ModelStatus
from tradebot.shadowlog import ShadowLog


def stamp(ns: int) -> msgpack.Timestamp:
    return msgpack.Timestamp(ns // 1_000_000_000, ns % 1_000_000_000)


def test_frames_keep_nanoseconds_and_drive_coverage(tmp_path):
    world = World(tmp_path)
    at = SESSION.tau(30)
    t_ns = store.to_ns(at) + 1
    quote = {"T": "q", "S": "AAPL", "t": stamp(t_ns), "bp": 1.0, "ap": 1.1, "bs": 1, "as": 1}
    bar = {"T": "b", "S": "AAPL", "t": stamp(store.to_ns(SESSION.open)), "o": 1, "h": 1, "l": 1,
           "c": 1, "v": 10, "vw": 1}  # fmt: skip
    stream.feed(world.runner, "stocks", msgpack.packb([quote, bar]), at)
    assert world.runner._quotes["AAPL"][0][0] == t_ns
    assert list(world.runner._bars["AAPL"]) == [0]
    stream.feed(world.runner, "news", msgpack.packb([{"T": "success", "msg": "connected"}]), at)
    assert not world.runner.coverage.connected
    stream.feed(world.runner, "news", msgpack.packb([{"T": "subscription", "news": ["*"]}]), at)
    assert world.runner.coverage.connected
    news = {"T": "n", "id": 5, "symbols": ["AAPL"], "headline": "h", "created_at": stamp(t_ns),
            "updated_at": "2026-12-07T15:00:00Z"}  # fmt: skip
    stream.feed(world.runner, "news", msgpack.packb([news]), at)
    assert world.runner.counts["news_pairs"] == 1
    stream.feed(world.runner, "news", msgpack.packb([{"T": "error", "code": 406}]), at + ms(1))
    assert not world.runner.coverage.connected
    stream.feed(world.runner, "stocks", b"\xc1garbage", at)
    stream.feed(world.runner, "stocks", [{"T": "q", "S": "AAPL"}], at)
    assert world.runner.counts["event:bad_frame"] == 1
    assert world.runner.counts["event:bad_message"] == 1


def test_the_recording_stream_stamps_every_frame_and_the_closed_socket():
    clock = SimulatedClock(SESSION.open)
    inbox = stream.Inbox(clock)

    class Socket:
        def __init__(self, run):
            self.run, self.frames = run, [b"a", b"b"]

        async def recv(self):
            if not self.frames:
                self.run.stopping = True
                raise TimeoutError
            clock.advance(5)
            return self.frames.pop(0)

        async def close(self):
            pass

    class Run:
        stopping = False

    client = stream.RecordingNewsStream("PKFAKE", "fake")
    client.inbox, client.source = inbox, "news"
    run = Run()
    client._ws = Socket(run)
    asyncio.run(client._consume(run))
    items = inbox.drain()
    assert [(kind, payload) for _, kind, _, payload in items] == [
        ("frame", b"a"), ("frame", b"b"), ("lost", None),
    ]  # fmt: skip
    assert items[1][0] - items[0][0] == ms(5)


def test_only_market_data_streams_are_opened():
    inbox = stream.Inbox(SimulatedClock())
    stocks = stream.stock_stream("PKFAKE", "fake", ["AAPL"], inbox)
    news = stream.news_stream("PKFAKE", "fake", inbox)
    assert stocks._client._endpoint == "wss://stream.data.alpaca.markets/v2/iex"
    assert news._client._endpoint == "wss://stream.data.alpaca.markets/v1beta1/news"
    assert {k for k, v in stocks._client._handlers.items() if v} == {"bars", "quotes"}


def test_the_driver_processes_what_was_received_before_a_snapshot_time(tmp_path):
    clock = SimulatedClock(SESSION.open)
    seen = []

    class Runner:
        def event(self, name, detail, at):
            seen.append(("data", detail))

    class Inbox(stream.Inbox):
        def drain(self, wait_s=0):
            clock.advance(wait_s * 1000)
            return super().drain(0)

    inbox = Inbox(clock)
    when = SESSION.open + timedelta(seconds=1)
    inbox.put("ntp", "bot", "before", at=when)
    inbox.put("ntp", "bot", "after", at=when + ms(1))
    shadow.drive([(when, lambda: seen.append(("action", clock.now())))], Runner(), inbox, clock)
    assert [s[0] for s in seen] in (["data", "action", "data"], ["data", "data", "action"])
    assert seen[0][1] == "before"


def test_nothing_in_the_shadow_code_can_place_an_order():
    """No order type, trading client or order path is imported or requested."""
    package = Path(shadow.__file__).parent
    modules = ["shadow", "runner", "stream", "alpaca_data", "download", "afterclose", "store",
               "shadowlog", "gate", "features", "news", "question", "decision"]  # fmt: skip
    for name in modules:
        tree = ast.parse((package / f"{name}.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom | ast.Import):
                imported = getattr(node, "module", "") or ""
                names = " ".join(a.name for a in node.names)
                assert "broker" not in imported + names, name
                assert "alpaca.trading" not in imported + names, name
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert "/orders" not in node.value and "/positions" not in node.value, name
                assert node.value.rstrip("/") != "https://api.alpaca.markets", name


class FakeCaller:
    def __init__(self, clock):
        self.clock = clock

    def warm(self):
        pass

    def close(self):
        pass

    def call(self, body, not_after=None):
        sent = self.clock.now()
        if not_after is not None and sent > not_after:
            return CallOutcome(None, None, None, None, None, "unsent_late")
        request = json.loads(body)
        model = request["model"]
        news = "material" in request["questions"]
        reply = news_reply(model) if news else price_reply(model)
        return CallOutcome(sent, sent + ms(5), 5.0, 200, reply, None)


def test_one_session_end_to_end_with_real_threads(tmp_path, monkeypatch):
    monkeypatch.setattr(shadow, "FINALIZE_AFTER", timedelta(milliseconds=800))
    # This checks the wiring on shared CI machines, which can stall for over 100 ms. The
    # exact send window is tested on a simulated clock (test_price_eligibility and the
    # caller tests), so it is widened here.
    window = ms(600)
    monkeypatch.setattr(shadow, "SEND_WINDOW", window)
    monkeypatch.setattr(decision, "SEND_WINDOW", window)
    clock = SystemClock()
    # a session placed so that the snapshot of bar 30 is 4 seconds from now
    kappa = clock.now() + timedelta(seconds=4)
    opened = kappa - timedelta(minutes=31, milliseconds=500)
    day = opened.astimezone(ET).date()
    session = Session(day, opened, opened + timedelta(minutes=390))
    tau = session.tau(30)

    def rfc(at):
        return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    messages = [(session.news_connect, "news", {"T": "subscription"})]
    for j in range(31):
        bar = {"T": "b", "S": "AAPL", "t": rfc(session.tau(j) - timedelta(minutes=1))}
        bar |= {k: 100 + j * 0.01 for k in ("o", "h", "l", "c", "vw")} | {"v": 10}
        messages.append((min(session.tau(j), clock.now()), "stocks", bar))
    quote = {"T": "q", "S": "AAPL", "t": rfc(tau - ms(100)), "bp": 100.0, "ap": 100.02}
    messages.append((tau, "stocks", quote))
    item = {"T": "n", "id": 1, "symbols": ["AAPL"], "headline": "Synthetic raises"}
    item |= {"created_at": rfc(tau), "updated_at": rfc(tau)}
    messages.append((clock.now() + ms(200), "news", item))

    paths = open_paths(tmp_path, smoke=True)
    runner = shadow.run_session(
        paths, session, pins(), True, {"AAPL": earlier()}, "hash", "sip", "unused", clock,
        [30], ["AAPL"], shadow.replay_streams(sorted(messages, key=lambda m: m[0])),
        make_caller=lambda: FakeCaller(clock), end=kappa + timedelta(seconds=1), workers=8,
    )  # fmt: skip
    log = ShadowLog(paths.log)
    calls = log.rows("SELECT * FROM calls ORDER BY seq")
    price = [c for c in calls if c["kind"] == "price"]
    assert [(c["reason"], c["outcome"]) for c in price] == [(None, "score")] * 8
    assert len([c for c in calls if c["kind"] == "news"]) == 4
    naive = kappa.astimezone(UTC).replace(tzinfo=None)
    assert all(timedelta() <= c["sent_at"] - naive <= window for c in price)
    assert {(c["served_model"], c["provider"]) for c in calls} == {
        identity(m) for m in PINNED_MODELS
    }
    assert len(log.rows("SELECT * FROM judgments")) == 4
    decisions = log.rows("SELECT * FROM decisions")
    assert len(decisions) == 8 and all(d["score"] == 0.6 for d in decisions)
    (snapshot,) = log.rows("SELECT * FROM snapshots")
    assert snapshot["decidable"] and timedelta() <= snapshot["written_at"] - naive < window
    log.close()
    assert list((paths.shadow / "recorded").rglob("*.parquet"))
    assert runner.cost_usd > 0
    assert not (tmp_path / "shadow").exists()  # smoke never touches the evaluation log
    shadow.smoke_report(paths)


def test_replayed_receipt_times_cut_at_the_last_snapshot(tmp_path):
    session = SESSION
    paths = open_paths(tmp_path, smoke=True)
    day = session.day
    minutes = (store.to_ns(session.open) + k * 60_000_000_000 for k in range(40))
    rows = [("AAPL", ns, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, ns) for ns in minutes]
    store.write_table(Unit("bars", "iex", "AAPL", day).path(paths), store.BARS, [rows])
    ns = store.to_ns(session.tau(30))
    quotes = [("AAPL", t, 1.0, 1.1, t, 0, 1.0, 1.0) for t in (ns, ns + 10**12)]
    store.write_table(Unit("quotes", "iex", "AAPL", day).path(paths), store.QUOTES, [quotes])
    messages = shadow.replay_messages(paths, session, "AAPL", [30], [])
    kinds = [m[2]["T"] for m in messages]
    assert kinds.count("b") == 31 and kinds.count("q") == 1
    assert all(at <= session.kappa(30) for at, _, _ in messages)


def test_one_failing_step_does_not_end_the_session(tmp_path, capsys):
    world = World(tmp_path)
    inbox = stream.Inbox(world.clock)
    ran = []

    def broken():
        raise RuntimeError("secret text")

    now = world.clock.now()
    shadow.drive([(now, broken), (now, lambda: ran.append(1))], world.runner, inbox, world.clock)
    assert ran == [1] and world.runner.counts["internal_error:RuntimeError"] == 1
    assert "secret text" not in capsys.readouterr().err


def test_a_status_from_another_m0_is_refused(tmp_path):
    ModelStatus(tmp_path / "s.json", "one", pins())
    with pytest.raises(GateError):
        ModelStatus(tmp_path / "s.json", "two", pins())
