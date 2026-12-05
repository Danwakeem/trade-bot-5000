"""Synthetic sessions, pins and replies for the edge-test tests. All numbers are invented."""

import json
import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

from tradebot import store
from tradebot.alpaca_data import Session, parse_calendar
from tradebot.clock import SimulatedClock
from tradebot.decision import PINNED_MODELS, CallOutcome
from tradebot.gate import PIN_RULE, ModelPin, authorize, manifest_hash
from tradebot.runner import ModelStatus, SessionRunner
from tradebot.shadowlog import ShadowLog
from tradebot.simulator import ineligibility

DAY = date(2026, 12, 7)
SESSION = parse_calendar([{"date": DAY.isoformat(), "open": "09:30", "close": "16:00"}])[0]
JEV = PINNED_MODELS[0]


def ms(n: float) -> timedelta:
    return timedelta(milliseconds=n)


def identity(model: str) -> tuple[str, str]:
    return (model + "-20261001", "Prov-" + model.split("/")[0])


def pins(**not_tested) -> dict[str, ModelPin]:
    return {
        m: ModelPin(m.split("/")[0], "Prov-" + m.split("/")[0], identity(m), not_tested.get(m))
        for m in PINNED_MODELS
    }


def m0_body(news="yes", model_pins=None) -> dict:
    """A complete synthetic manifest whose pins and identities match `pins()`."""
    models = {}
    model_pins = model_pins or pins()
    for model, pin in model_pins.items():
        none = pin.not_tested == "no endpoint"
        listing = [{"tag": "other/fp8", "provider_name": "Other"},
                   {"tag": pin.tag, "provider_name": pin.provider_name}]  # fmt: skip
        served, provider = pin.identity
        models[model] = {
            "endpoint_listing": [] if none else listing,
            "tag": None if none else pin.tag,
            "provider_name": None if none else pin.provider_name,
            "identity": None if pin.not_tested else {"model": served, "provider": provider},
            "not_tested": pin.not_tested,
        }

    def threshold(model=None, variant=None):
        untested = model is not None and model_pins[model].not_tested
        if untested or (variant == "news" and news == "no"):
            return {"not_tested": "synthetic"}
        return {"theta": 0.5, "comparator": ">"}

    thresholds = {f"{m}|{v}": threshold(m, v) for m in PINNED_MODELS for v in ("no_news", "news")}
    return {
        "plan_commit": "0123456789abcdef" * 2 + "01234567",
        "exec_feed": "sip",
        "probe_lines": ["synthetic", "outcome: EXEC_FEED = sip (synthetic)"],
        "panel": list(PINNED_MODELS),
        "models": models,
        "news_entitlement": news,
        "pin_rule": PIN_RULE,
        "thresholds": thresholds | {"b3": threshold()},
        "b4_no_news": {"C": 0.1, "coefficients_sha256": "ab" * 32, "threshold": threshold()},
    }


def write_m0(root, body=None, digest=None):
    body = body or m0_body()
    path = root / "manifest" / "M0.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"manifest": "M0", "body": body, "sha256": digest or manifest_hash(body)}
    path.write_text(json.dumps(document))
    return path


def permit(root, news="yes", model_pins=None):
    """An evaluation permit on a synthetic M0 under `root`."""
    write_m0(root, m0_body(news, model_pins))
    return authorize(root, smoke=False)


def eligible(kappa, sigma, sent, received, computed=True, dispatched=True):
    """Datetimes in, the simulator's `ineligibility` out. News calls: kappa=sigma=None."""
    ns = lambda t: None if t is None else store.to_ns(t)  # noqa: E731
    why = ineligibility(
        ns(sent), ns(received), is_price=kappa is not None, kappa=ns(kappa), sigma=ns(sigma),
        computed=computed, dispatched=dispatched,
    )  # fmt: skip
    return why is None, why


def D(value) -> Decimal:
    return Decimal(str(value))


def price_reply(model=JEV, up=0.6, served=None, provider=None, **extra) -> bytes:
    served = served or identity(model)[0]
    provider = provider or identity(model)[1]
    rest = round((1 - up) / 2, 6)
    probabilities = {"up": up, "down": rest, "flat": rest}
    choice = max(probabilities, key=probabilities.get)
    body = {
        "model": served,
        "provider": provider,
        "answers": {
            "direction_5m": {"type": "choice", "choice": choice, "probabilities": probabilities}
        },
        "usage": {"input_tokens": 600, "output_tokens": 0, "cost": 0.000025},
    }
    return json.dumps(body | extra).encode()


def news_reply(model=JEV, noul=0.9, tone="positive", **extra) -> bytes:
    served, provider = identity(model)
    probabilities = {t: float(t == tone) for t in ("positive", "negative", "neutral")}
    body = {
        "model": served,
        "provider": provider,
        "answers": {
            "material": {"type": "noul", "noul": noul},
            "tone": {"type": "choice", "choice": tone, "probabilities": probabilities},
        },
        "usage": {"input_tokens": 300, "output_tokens": 0, "cost": 0.000012},
    }
    return json.dumps(body | extra).encode()


def outcome(job, body=None, sent=None, latency=300, status=200, failure=None, at=None):
    """`sent` is measured from kappa (price) or from `at` (news)."""
    start = (job.kappa or at) + (ms(20) if sent is None else sent)
    if failure:
        sent_at = None if failure.startswith("unsent") else start
        return CallOutcome(sent_at, None, None, None, None, failure)
    return CallOutcome(start, start + ms(latency), latency, status, body, None)


def earlier(sessions=20, volume=100.0) -> list[dict]:
    return [{i: volume for i in range(390)} for _ in range(sessions)]


NEXT_SESSION = parse_calendar([{"date": "2026-12-08", "open": "09:30", "close": "16:00"}])[0]


class Warm:
    """A fake price caller that is always connected."""

    def warm(self):
        pass

    def ready(self):
        return True

    def close(self):
        pass


def warm_up(dispatcher, count):
    """Warm every connection and wait: a call without a warm one is never sent."""
    end = time.monotonic() + 10
    dispatcher.warm()
    while dispatcher.ready_connections() < count:
        dispatcher.warm()  # one still reading an answer was skipped
        assert time.monotonic() < end, "connections did not warm"
        threading.Event().wait(0.005)


class World:
    """A SessionRunner on a simulated clock under a synthetic M0 in `root`."""

    def __init__(self, root, symbols=("AAPL",), news=True, model_pins=None, session=SESSION):
        self.session: Session = session
        self.symbols = symbols
        self.clock = SimulatedClock(session.open)
        self.permit = permit(root, "yes" if news else "no", model_pins)
        self.log = ShadowLog(self.permit)
        self.recorder = store.Recorder(self.permit, self.permit.paths.shadow / "recorded", "run")
        self.status = ModelStatus(self.permit, self.permit.m0.sha256, self.permit.m0.models)
        self.runner = SessionRunner(
            self.permit, session, self.status, self.log, self.recorder,
            {s: earlier() for s in symbols}, self.clock, "run", [session, NEXT_SESSION],
            symbols=symbols,
        )  # fmt: skip

    def bar(self, i, symbol="AAPL", close=None, received: datetime | None = None, volume=100):
        close = D(close or round(100 + i * 0.01, 2))
        t_ns = store.to_ns(self.session.tau(i) - timedelta(minutes=1))
        values = (close, close, close, close, volume, close)
        self.runner.on_bar(symbol, t_ns, values, received or self.session.tau(i) + ms(200))

    def quote(self, at: datetime, bid=100.0, ask=100.02, symbol="AAPL", received=None):
        sizes = (1, 1)
        received = received or at + ms(20)
        self.runner.on_quote(symbol, store.to_ns(at), D(bid), D(ask), sizes, received)

    def market(self, i, symbols=None):
        """Bars 0..i and a fresh quote for the snapshot of bar i."""
        for symbol in symbols or self.symbols:
            for j in range(i + 1):
                if j not in self.runner._bars[symbol]:
                    self.bar(j, symbol)
            self.quote(self.session.tau(i) - timedelta(seconds=1), symbol=symbol)

    def snapshot(self, i, late=timedelta()):
        self.clock.set(self.session.kappa(i) + late)
        jobs = self.runner.snapshot(i)
        self.runner.join_commits()
        return jobs

    def connect_news(self):
        self.runner.on_news_connection(True, self.session.news_connect + ms(500))

    def headline(self, at: datetime, article="1", symbols=("AAPL",), text="Synthetic raises"):
        ns = store.to_ns(at)
        self.runner.on_news(article, symbols, text, "s", ns, ns, at)

    def judge(self, at: datetime, model=JEV, body=None, latency=300, **kwargs):
        job, _ = self.runner.news_job(model, at)
        if job is not None:
            result = outcome(
                job, body or news_reply(model), sent=timedelta(), latency=latency, at=at, **kwargs
            )
            self.runner.on_result(job, result)
        return job

    def rows(self, table, where="TRUE"):
        return self.log.rows(f"SELECT * FROM {table} WHERE {where}")
