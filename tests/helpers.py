"""Shared fakes and builders."""

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tradebot.clock import SimulatedClock
from tradebot.config import load_config
from tradebot.decision import OpenRouterClient
from tradebot.market import Bar

FIXTURES = Path(__file__).parent / "fixtures"
MODEL = "typesafe/jev-1.14"
SECRET = "sk-or-test-SECRET-9f3a2c"
OPEN = datetime(2026, 11, 17, 14, 30, tzinfo=UTC)  # 09:30 New York


def minute(n: float) -> datetime:
    return OPEN + timedelta(minutes=n)


def bar(n, open=100.0, high=100.0, low=100.0, close=100.0, symbol="SYNA", volume=1000.0) -> Bar:
    return Bar(symbol, minute(n), open, high, low, close, volume, close)


def choice_answer(up=0.8, down=0.1, flat=0.1, choice="up"):
    return {
        "type": "choice",
        "choice": choice,
        "probabilities": {"up": up, "down": down, "flat": flat},
    }


def response(model=MODEL, provider="TypeSafe", answers=None, **extra) -> bytes:
    body = {
        "model": model,
        "provider": provider,
        "answers": {"direction": choice_answer()} if answers is None else answers,
        "usage": {"input_tokens": 10, "output_tokens": 0, "cost": 0.00002},
    }
    return json.dumps(body | extra).encode()


class FakeTransport:
    """Replies with a fixed (status, body) or raises, after moving the clock."""

    def __init__(self, clock=None, status=200, body=None, error=None, latency_ms=0):
        self.clock, self.status, self.error, self.latency_ms = clock, status, error, latency_ms
        self.body = response() if body is None else body
        self.requests = []

    def post(self, headers, body, timeout_s):
        self.requests.append((headers, json.loads(body), timeout_s))
        if self.clock:
            self.clock.advance(self.latency_ms)
        if self.error:
            raise self.error
        return self.status, self.body


def client(transport, clock=None, key=SECRET, **kwargs) -> OpenRouterClient:
    clock = clock or transport.clock or SimulatedClock()
    return OpenRouterClient(MODEL, transport, clock, key_provider=lambda: key, **kwargs)


def config(**changes):
    return dataclasses.replace(load_config(FIXTURES / "replay.toml"), **changes)
