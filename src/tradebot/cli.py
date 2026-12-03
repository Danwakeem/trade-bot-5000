"""`tradebot replay`: replay recorded data against the FAKE model and the FAKE broker.

It makes no network calls and reads no API key. There is deliberately no option here
to use the real endpoint.
"""

import argparse
import uuid
from pathlib import Path

from tradebot.broker import FakeBroker
from tradebot.clock import SimulatedClock
from tradebot.config import load_config
from tradebot.datasource import ReplayDataSource
from tradebot.decision import OpenRouterClient
from tradebot.declog import DecisionLog
from tradebot.engine import Engine
from tradebot.fakes import FakeModelTransport


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tradebot", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    replay = commands.add_parser("replay", help="offline replay with a fake model and broker")
    replay.add_argument("--data", type=Path, required=True, help="directory of Parquet files")
    replay.add_argument("--config", type=Path, required=True, help="TOML run configuration")
    replay.add_argument("--log", type=Path, default=Path("data/decisions.duckdb"))
    replay.add_argument("--model-latency-ms", type=float, default=200)
    args = parser.parse_args(argv)

    config = load_config(args.config)
    clock = SimulatedClock()
    client = OpenRouterClient(
        config.model,
        FakeModelTransport(clock, args.model_latency_ms),
        clock,
        key_provider=lambda: "not-a-real-key",
    )
    data = ReplayDataSource.from_directory(args.data)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    decision_log = DecisionLog(args.log)
    run_id = uuid.uuid4().hex
    try:
        engine = Engine(config, clock, data, client, FakeBroker(), decision_log, run_id)
        counts = engine.run(set_clock=clock.set)
        trades = decision_log.rows(
            "SELECT exit_reason, count(*) AS n FROM trades WHERE run_id = ? "
            "GROUP BY exit_reason ORDER BY exit_reason",
            [run_id],
        )
    finally:
        decision_log.close()
    print(f"run {run_id} (FAKE model, FAKE broker) -> {args.log}")
    print("bar-based fills: NOT the pre-registered simulator (plan §4.5)")
    for (action, reason), n in sorted(counts.items()):
        print(f"{n:5d}  {action:11s} {reason}")
    print("trades by exit:", {t["exit_reason"]: t["n"] for t in trades} or "none")
    return 0
