"""The engine end to end over the synthetic fixtures."""

import dataclasses
import json
from datetime import timedelta

import pytest
from helpers import FIXTURES, SECRET, FakeTransport, client, config, response

from tradebot.broker import FakeBroker
from tradebot.cli import main
from tradebot.clock import SimulatedClock
from tradebot.datasource import ReplayDataSource
from tradebot.declog import DecisionLog
from tradebot.engine import Engine
from tradebot.fakes import FakeModelTransport
from tradebot.market import read_parquet

MARKET = FIXTURES / "market"
SYMBOLS = ("SYNA", "SYNB")
MINUTES = 40  # bars per day in the fixtures
DAY2 = "2026-11-17"


def replay(tmp_path, transport=None, delay_ms=100, data=None, **changes):
    """Replay the fixtures. `transport` is a factory taking the clock."""
    clock = SimulatedClock()
    transport = transport(clock) if transport else FakeModelTransport(clock)
    data = data or ReplayDataSource.from_directory(MARKET)
    data._delay = timedelta(milliseconds=delay_ms)
    log = DecisionLog(tmp_path / "decisions.duckdb")
    engine = Engine(
        config(**changes), clock, data, client(transport, clock), FakeBroker(), log, "r"
    )
    engine.run(set_clock=clock.set)
    return log


def decisions(log, where="true"):
    return log.rows(f"SELECT * FROM decisions WHERE {where} ORDER BY ts, symbol")


def orders(log):
    return decisions(log, "action = 'order'")


def test_one_row_per_symbol_per_bar_with_reasons_and_served_model(tmp_path):
    log = replay(tmp_path)
    rows = decisions(log)
    assert len(rows) == len(SYMBOLS) * MINUTES * 2
    assert len({(r["ts"], r["symbol"]) for r in rows}) == len(rows)
    assert all(r["reason"] and r["action"] for r in rows)
    assert all(r["feed"] == "synthetic" and len(r["question_hash"]) == 64 for r in rows)

    def one(symbol, closes):
        (row,) = decisions(log, f"symbol = '{symbol}' AND ts = TIMESTAMP '{DAY2} {closes}'")
        return row

    assert one("SYNB", "15:01:00")["reason"] == "data_gap"
    assert one("SYNB", "15:06:00")["reason"] == "stale_data"
    assert decisions(log, "reason LIKE 'missing_features:%'")

    decided = decisions(log, "model_ms IS NOT NULL")
    assert decided
    for row in decided:
        assert row["model"] == row["served_model"] == "typesafe/jev-1.14"
        assert row["provider"] == "FakeProvider"
        assert sum(json.loads(row["probabilities"]).values()) == pytest.approx(1)
        assert (row["model_ms"], row["cost"]) == (200, 0)
        assert row["feature_ms"] == 0
    # 100 ms arrival + 200 ms model; a news judgment on the same bar counts too.
    judged_on = {(n["ts"], n["symbol"]) for n in log.rows("SELECT * FROM news")}
    for row in decided:
        assert row["total_ms"] == (500 if (row["ts"], row["symbol"]) in judged_on else 300)
    assert orders(log)
    assert all(json.loads(r["probabilities"])["up"] > 0.5 for r in orders(log))
    assert all(r["submit_ms"] == 0 for r in orders(log))


def test_replay_trades_follow_the_stop_first_rule(tmp_path):
    log = replay(tmp_path)
    trades = log.rows("SELECT * FROM trades")
    assert trades
    bars = {(b.symbol, b.ts.replace(tzinfo=None)): b for b in read_parquet(MARKET, "bars")}
    both_inside = 0
    for trade in trades:
        exit_bar = bars[(trade["symbol"], trade["exit_ts"] - timedelta(minutes=1))]
        stop = trade["entry_price"] * (1 - 0.002)
        target = trade["entry_price"] * (1 + 0.003)
        if exit_bar.low <= stop and exit_bar.high >= target:
            both_inside += 1
            assert trade["exit_reason"] == "stop"
        if trade["exit_reason"] == "stop":
            assert trade["exit_price"] <= stop + 1e-9
    assert both_inside, "the fixtures must exercise the stop-first case"
    # Each trade comes from a logged order.
    ordered = {(r["symbol"], r["ts"]) for r in orders(log)}
    assert {(t["symbol"], t["decided_at"]) for t in trades} <= ordered


def test_news_appears_only_after_arrival_and_a_refusal_gives_none(tmp_path):
    log = replay(tmp_path)
    for row in decisions(log, "symbol = 'SYNA' AND model_ms IS NOT NULL"):
        news = json.loads(row["features"])["news"]
        # n1 arrives 14:48:20; its created_at (14:45:20) must not matter.
        arrived = str(row["ts"]) >= f"{DAY2} 14:49:00"
        assert news["material_positive_15m"] is (arrived and str(row["ts"]) <= f"{DAY2} 15:03:00")
        assert (news["minutes_since_material_60m"] is not None) is arrived
    refused = decisions(
        log,
        f"symbol = 'SYNB' AND model_ms IS NOT NULL AND ts >= TIMESTAMP '{DAY2} 14:51:00'",
    )
    assert refused
    assert all("news" not in json.loads(r["features"]) for r in refused)
    judged = {r["news_id"]: r for r in log.rows("SELECT * FROM news")}
    assert (judged["n1"]["tone"], judged["n1"]["reason"]) == ("positive", None)
    assert (judged["n2"]["tone"], judged["n2"]["reason"]) == (None, "refusal")


def test_news_can_be_switched_off(tmp_path):
    log = replay(tmp_path, use_news=False)
    assert log.rows("SELECT * FROM news") == []
    assert all("news" not in json.loads(r["features"] or "{}") for r in decisions(log))


@pytest.mark.parametrize(
    "delay_ms,model_ms,reason",
    [
        (700, 900, "budget_exceeded"),  # both parts within limits, the total is not
        (1600, 10, "budget_exceeded"),  # bar arrived too late to start
        (100, 1200, "timeout"),
    ],
)
def test_a_missed_budget_skips_the_bar_and_logs_why(tmp_path, delay_ms, model_ms, reason):
    log = replay(
        tmp_path,
        transport=lambda clock: FakeModelTransport(clock, model_ms),
        delay_ms=delay_ms,
        use_news=False,
    )
    assert orders(log) == []
    assert log.rows("SELECT * FROM trades") == []
    hit = decisions(log, f"reason LIKE '{reason}%'")
    assert hit
    if reason == "budget_exceeded":
        assert all(r["action"] == "skipped" and r["total_ms"] > 1500 for r in hit)


def test_exactly_on_budget_still_orders(tmp_path):
    log = replay(
        tmp_path, transport=lambda c: FakeModelTransport(c, 900), delay_ms=600, use_news=False
    )
    assert orders(log)


def test_a_slow_submit_is_cancelled(tmp_path):
    clock = SimulatedClock()

    class SlowBroker(FakeBroker):
        def submit(self, order):
            super().submit(order)
            clock.advance(2000)

    log = DecisionLog(tmp_path / "d.duckdb")
    data = ReplayDataSource.from_directory(MARKET)
    subject = client(FakeModelTransport(clock), clock)
    Engine(config(), clock, data, subject, SlowBroker(), log, "r").run(set_clock=clock.set)
    assert decisions(log, "reason = 'submit_budget_exceeded'")
    assert orders(log) == []
    assert log.rows("SELECT * FROM trades") == []


@pytest.mark.parametrize(
    "transport",
    [
        {"error": TimeoutError(SECRET)},
        {"error": ConnectionResetError(SECRET)},
        {"status": 402, "body": SECRET.encode()},
        {"status": 403},
        {"status": 500},
        {"body": b"not json " + SECRET.encode()},
        {"body": response(answers={"direction": {"type": "refusal"}})},
        {"body": response(model=f"other/{SECRET}", provider=SECRET)},
    ],
)
def test_no_failure_becomes_a_trade_and_the_key_stays_out_of_the_log(tmp_path, transport, caplog):
    log = replay(tmp_path, transport=lambda c: FakeTransport(c, **transport), use_news=True)
    assert len(decisions(log)) == len(SYMBOLS) * MINUTES * 2
    assert decisions(log, "action = 'no_decision'")
    assert decisions(log, "action IN ('order', 'no_trade')") == []
    assert log.rows("SELECT * FROM trades") == []
    everything = repr(decisions(log)) + repr(log.rows("SELECT * FROM news"))
    log.close()
    assert SECRET not in everything + caplog.text
    assert SECRET.encode() not in (tmp_path / "decisions.duckdb").read_bytes()


def test_a_broken_client_still_logs_every_bar_and_trades_nothing(tmp_path):
    class Broken:
        model = "typesafe/jev-1.14"

        def decide(self, state):
            raise RuntimeError(SECRET)

        judge_news = decide

    clock = SimulatedClock()
    log = DecisionLog(tmp_path / "d.duckdb")
    data = ReplayDataSource.from_directory(MARKET)
    Engine(config(), clock, data, Broken(), FakeBroker(), log, "r").run(set_clock=clock.set)
    assert len(decisions(log)) == len(SYMBOLS) * MINUTES * 2
    assert decisions(log, "reason = 'error:RuntimeError'")
    assert orders(log) == []
    assert SECRET not in repr(decisions(log))


@pytest.mark.parametrize(
    "thresholds,reason",
    [({}, "no_threshold_for_model"), ({"typesafe/jev-1.14": 0.99}, "below_threshold")],
)
def test_without_a_cleared_threshold_there_is_no_order(tmp_path, thresholds, reason):
    log = replay(tmp_path, thresholds=thresholds)
    assert decisions(log, f"reason = '{reason}'")
    assert orders(log) == []


def test_stale_quotes_never_reach_the_model(tmp_path):
    quotes = [
        dataclasses.replace(q, ts=q.ts - timedelta(seconds=5))
        for q in read_parquet(MARKET, "quotes")
    ]
    data = ReplayDataSource(read_parquet(MARKET, "bars"), quotes, [])
    log = replay(tmp_path, data=data)
    assert decisions(log, "model_ms IS NOT NULL") == []
    assert decisions(log, "reason = 'stale_data'")


def test_the_client_must_be_the_configured_model(tmp_path):
    clock = SimulatedClock()
    with pytest.raises(ValueError, match="different models"):
        Engine(
            config(model="liquid/d1.2"),
            clock,
            ReplayDataSource([], [], []),
            client(FakeTransport(clock)),
            FakeBroker(),
            DecisionLog(tmp_path / "d.duckdb"),
            "r",
        )


def test_replay_command_runs_without_a_key(tmp_path, capsys):
    out = tmp_path / "nested" / "d.duckdb"
    args = ["replay", "--data", str(MARKET), "--config", str(FIXTURES / "replay.toml")]
    assert main(args + ["--log", str(out)]) == 0
    assert "FAKE model" in capsys.readouterr().out
    assert len(DecisionLog(out).rows("SELECT * FROM decisions")) == 160
