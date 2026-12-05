"""The streams, the driver's timing, and one whole session with real threads and fake calls."""

import ast
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from plan_helpers import (
    SESSION,
    D,
    Warm,
    World,
    earlier,
    identity,
    ms,
    news_reply,
    permit,
    price_reply,
)

from tradebot import runner as runner_module
from tradebot import shadow, simulator, store, stream
from tradebot.alpaca_data import Session
from tradebot.clock import SimulatedClock, SteadyClock
from tradebot.decision import PINNED_MODELS, CallOutcome
from tradebot.download import Unit
from tradebot.gate import GateError
from tradebot.market import ET
from tradebot.runner import ModelStatus
from tradebot.shadowlog import ShadowLog


def rfc(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def frame(*messages: str) -> str:
    return "[" + ",".join(messages) + "]"


def test_frames_keep_nanoseconds_and_drive_coverage(tmp_path):
    world = World(tmp_path)
    at = SESSION.tau(30)
    t_ns = store.to_ns(at) + 1
    stamp = rfc(at).replace("000000Z", "000000001Z")
    quote = f'{{"T":"q","S":"AAPL","t":"{stamp}","bp":1.0,"ap":1.1,"bs":1,"as":1}}'
    bar = (f'{{"T":"b","S":"AAPL","t":"{rfc(SESSION.open)}","o":1,"h":1,"l":1,'
           '"c":1,"v":10,"vw":1}')  # fmt: skip
    stream.feed(world.runner, "stocks", frame(quote, bar), at)
    assert world.runner._quotes["AAPL"][0][0] == t_ns
    assert list(world.runner._bars["AAPL"]) == [0]
    stream.feed(world.runner, "news", '[{"T":"success","msg":"connected"}]', at)
    assert not world.runner.coverage.connected
    stream.feed(world.runner, "news", '[{"T":"subscription","news":["*"]}]', at)
    assert world.runner.coverage.connected
    news = (f'{{"T":"n","id":5,"symbols":["AAPL"],"headline":"h","created_at":"{stamp}",'
            '"updated_at":"2026-12-07T15:00:00Z"}')  # fmt: skip
    stream.feed(world.runner, "news", frame(news), at)
    assert world.runner.counts["news_pairs"] == 1
    stream.feed(world.runner, "news", '[{"T":"error","code":406}]', at + ms(1))
    assert not world.runner.coverage.connected
    stream.feed(world.runner, "stocks", "garbage", at)
    stream.feed(world.runner, "stocks", '[{"T":"q","S":"AAPL","bs":1,"as":1}]', at)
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
    items = inbox.drain(everything=True)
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
        def drain(self, wait_s=0, everything=False):
            clock.advance(wait_s * 1000)
            return super().drain(0, everything)

    inbox = Inbox(clock)
    when = SESSION.open + timedelta(seconds=1)
    inbox.put("ntp", "bot", "before", at=when)
    inbox.put("ntp", "bot", "after", at=when + ms(1))
    events = [(when, lambda: seen.append(("action", clock.now()))), (when + ms(10), lambda: None)]
    shadow.drive(events, Runner(), inbox, clock)
    assert [s[0] for s in seen] == ["data", "action", "data"]
    assert seen[0][1] == "before"


def test_nothing_in_the_shadow_code_can_place_an_order():
    """No order type, trading client or order path is imported or requested."""
    package = Path(shadow.__file__).parent
    modules = ["shadow", "runner", "stream", "alpaca_data", "download", "afterclose", "store",
               "shadowlog",
               "gate", "redact", "features", "news", "question", "decision"]  # fmt: skip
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


class FakeCaller(Warm):
    def __init__(self, clock):
        self.clock = clock

    def start(self, body, may_send=None):
        sent = self.clock.now()
        if refusal := may_send(sent):
            return refusal
        self.body = body
        return SimpleNamespace(sent_at=sent, push=lambda: True)

    def receive(self, sent_at, publish, lock):
        reply = self._reply(json.loads(self.body))
        with lock:
            publish(CallOutcome(sent_at, self.clock.now(), 5.0, 200, reply, None))

    def call(self, body, may_send=None, publish=None, lock=None, sending=None):
        sent = self.clock.now()
        refusal = may_send(sent) if may_send else None
        if refusal:
            publish(CallOutcome(None, None, None, None, None, refusal))
            return
        reply = self._reply(json.loads(body))
        with lock:
            publish(CallOutcome(sent, self.clock.now(), 5.0, 200, reply, None))

    def _reply(self, request):
        model = request["model"]
        return news_reply(model) if "material" in request["questions"] else price_reply(model)


def test_one_session_end_to_end_with_real_threads(tmp_path, monkeypatch):
    _one_session_end_to_end(tmp_path, monkeypatch, SteadyClock())


def test_one_session_end_to_end_before_the_news_connect_time(tmp_path, monkeypatch):
    start = datetime(2026, 12, 2, 0, 45, tzinfo=ET)  # before 08:55 ET, whenever this runs
    _one_session_end_to_end(tmp_path, monkeypatch, SteadyClock(wall=lambda: start))


def _one_session_end_to_end(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(shadow, "FINALIZE_AFTER", timedelta(milliseconds=800))
    monkeypatch.setattr(stream, "sntp_offset_ms", lambda: 0.0)
    # This checks the wiring on shared CI machines, which can stall for over 100 ms. The
    # exact send window is swept on a simulated clock (test_findings), so it is widened.
    window = ms(600)
    monkeypatch.setattr(runner_module, "SEND_LIMIT", 600_000_000)
    monkeypatch.setattr(simulator, "SEND_LIMIT", 600_000_000)
    # a session placed so that the snapshot of bar 30 is 4 seconds from now
    kappa = clock.now() + timedelta(seconds=4)
    opened = kappa - timedelta(minutes=31, milliseconds=500)
    day = opened.astimezone(ET).date()
    session = Session(day, opened, opened + timedelta(minutes=390))
    tau = session.tau(30)

    messages = [(min(session.news_connect, clock.now()), "news", {"T": "subscription"})]
    for j in range(31):
        bar = {"T": "b", "S": "AAPL", "t": rfc(session.tau(j) - timedelta(minutes=1))}
        bar |= {k: D(100 + j) / 100 + 99 for k in ("o", "h", "l", "c", "vw")} | {"v": 10}
        messages.append((min(session.tau(j), clock.now()), "stocks", bar))
    quote = {"T": "q", "S": "AAPL", "t": rfc(tau - ms(100)), "bp": D("100.00"), "ap": D("100.02")}
    quote |= {"bs": 1, "as": 1}
    messages.append((tau, "stocks", quote))
    item = {"T": "n", "id": 1, "symbols": ["AAPL"], "headline": "Synthetic raises"}
    item |= {"created_at": rfc(tau), "updated_at": rfc(tau)}
    messages.append((clock.now() + ms(200), "news", item))

    arm = permit(tmp_path)
    runner = shadow.run_session(
        arm, session, [session], {"AAPL": earlier()}, "unused-key", clock, [30], ["AAPL"],
        shadow.replay_streams(sorted(messages, key=lambda m: m[0])),
        make_caller=lambda: FakeCaller(clock), end=kappa + timedelta(seconds=1), workers=8,
    )  # fmt: skip
    log = ShadowLog(arm)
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
    (commit,) = log.rows("SELECT * FROM snapshot_commits")
    assert snapshot["decidable"] and timedelta() <= commit["committed_at"] - naive < window
    (run,) = log.rows("SELECT * FROM runs")
    assert run["m0_sha256"] == arm.m0.sha256 and run["exec_feed"] == "sip"
    log.close()
    assert list((arm.paths.shadow / "recorded").rglob("*.parquet"))
    assert runner.cost_usd > 0
    shadow.smoke_report(arm)


def test_replayed_receipt_times_cut_at_the_last_snapshot(tmp_path):
    session = SESSION
    arm = permit(tmp_path)
    paths, day, one = arm.paths, session.day, D("1.0")
    minutes = (store.to_ns(session.open) + k * 60_000_000_000 for k in range(40))
    rows = [("AAPL", ns, one, one, one, one, 1, one, ns) for ns in minutes]
    store.write_table(arm, Unit("bars", "iex", "AAPL", day).path(paths), store.BARS, [rows])
    ns = store.to_ns(session.tau(30))
    quotes = [("AAPL", t, one, D("1.1"), t, 0, 1, 1, True) for t in (ns, ns + 10**12)]
    unit = Unit("quotes", "iex", "AAPL", day)
    store.write_table(arm, unit.path(paths), store.QUOTES, [quotes])
    messages = shadow.replay_messages(paths, session, "AAPL", [30], [])
    kinds = [m[2]["T"] for m in messages]
    assert kinds.count("b") == 31 and kinds.count("q") == 1
    assert all(at <= session.kappa(30) for at, _, _ in messages)


def test_one_failing_step_does_not_end_the_session(tmp_path, capsys):
    world = World(tmp_path)

    class Inbox(stream.Inbox):
        def drain(self, wait_s=0, everything=False):
            world.clock.advance(wait_s * 1000)
            return super().drain(0, everything)

    ran = []

    def broken():
        raise RuntimeError("secret text")

    now = world.clock.now()
    inbox = Inbox(world.clock)
    shadow.drive([(now, broken), (now, lambda: ran.append(1))], world.runner, inbox, world.clock)
    assert ran == [1] and world.runner.counts["internal_error:RuntimeError"] == 1
    assert "secret text" not in capsys.readouterr().err


def test_a_status_from_another_m0_is_refused(tmp_path):
    arm = permit(tmp_path)
    ModelStatus(arm, "one", arm.m0.models)
    with pytest.raises(GateError):
        ModelStatus(arm, "two", arm.m0.models)
