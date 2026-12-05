"""A synthetic study: a shadow log, execution quotes, and the REAL seal and coverage code.

Every price, score and symbol-day is invented. One symbol, so that a session needs only
349 snapshot records to be a sample day.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from plan_helpers import m0_body, write_m0

from tradebot import evaluate, store
from tradebot.afterclose import after_close, session_units
from tradebot.alpaca_data import parse_calendar
from tradebot.decision import PINNED_MODELS
from tradebot.download import Unit
from tradebot.gate import authorize, manifest_hash
from tradebot.sessions import MS, SEC, Session, et_ns
from tradebot.shadowlog import ShadowLog

SYMBOL = "AAPL"
SYMBOLS = (SYMBOL,)
JEV = PINNED_MODELS[0]
DAYS = [date(2026, 11, 17), date(2026, 11, 18), date(2026, 11, 19)]
LATER = [date(2026, 11, d) for d in (20, 23, 24, 25)]  # room for five retries
CALENDAR = parse_calendar(
    [{"date": d.isoformat(), "open": "09:30", "close": "16:00"} for d in DAYS + LATER]
)
NOW = datetime(2026, 11, 26, 1, 0, tzinfo=UTC)
FEATURES = {
    "ret_1m_bps": 0.0, "ret_5m_bps": 0.0, "ret_15m_bps": 0.0, "vol_1m_bps": 4.0,
    "spread_bps": 8.0, "rel_volume_5m": 1.0, "minutes_since_open": 46, "vwap_dist_bps": 0.0,
}  # fmt: skip

# Appendix A3 and A4: FAKE's ledger, on a real ticker.
LEDGER = [
    ("10:15:01.000", "50.01", "50.04"),
    ("10:15:03.000", "0.00", "50.01"),  # invalid
    ("10:15:04.000", "50.00", "50.02"),  # fills 39 @ 50.02
    ("10:17:30.000", "50.09", "50.11"),
    ("10:20:04.000", "49.94", "49.96"),  # stop
]


def instant(ns: int) -> datetime:
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=ns // 1000)


def index(day: date, tau: str) -> int:
    return (et_ns(day, tau) - Session(day).open) // (60 * SEC) - 1


class Study:
    def __init__(self, root, body=None, init=True):
        self.root = root
        write_m0(root, body or no_b4())
        self.permit = authorize(root, smoke=False)
        self.paths = self.permit.paths
        if init:
            evaluate.initialise(root)

    def session(
        self,
        day: date = DAYS[0],
        signals=("10:15:00",),
        ledger=LEDGER,
        score=0.55,
        models=(JEV,),
        commit_ms=200,
        quote=("49.98", "50.02"),
        features=None,
        news_bar=False,
        seal=True,
        run_id="r1",
        quotes_until=None,
    ):
        """Snapshot records for every eligible bar; model answers at `signals` only."""
        session = Session(day)
        log = ShadowLog(self.permit)
        common = {"run_id": run_id, "session": day.isoformat()}
        log.add("runs", common | {"smoke": False})
        wanted = {index(day, tau): tau for tau in signals}
        snapshots, commits, calls, decisions = [], [], [], []
        for i in session.eligible_bars:
            tau, kappa = session.tau(i), session.kappa(i)
            values = FEATURES | (features or {}).get(wanted.get(i), {})
            values["minutes_since_open"] = i + 1
            snapshots.append(
                common | {
                    "symbol": SYMBOL, "i": i, "tau": instant(tau), "kappa": instant(kappa),
                    "decidable": True, "news_covered": True, "support": True,
                    "features": values, "quote_t_ns": tau - 1800 * MS,
                    "quote_received_at": instant(tau - 1700 * MS),
                    "bid": Decimal(quote[0]), "ask": Decimal(quote[1]),
                }
            )  # fmt: skip
            commits.append(common | {"i": i, "committed_at": instant(kappa + commit_ms * MS)})
            for model in PINNED_MODELS:
                decisions.append(
                    common | {"symbol": SYMBOL, "i": i, "model": model, "variant": "news",
                              "news_bar": news_bar}
                )  # fmt: skip
        for i in wanted:
            for model in models:
                for variant in ("no_news", "news") if news_bar else ("no_news",):
                    calls.append(
                        self.call(day, i, model, variant, score, seq=len(calls), run_id=run_id)
                    )
        log.add("snapshots", *snapshots)
        log.add("snapshot_commits", *commits)
        log.add("calls", *calls)
        log.add("decisions", *decisions)
        log.close()
        if seal:  # without after-close there is no execution data either
            self.quotes(day, ledger, until=quotes_until)
            self.after_close(day)

    def call(self, day, i, model, variant, score, seq=0, run_id="r1", kind="price",
             klass="match", sent=None, received=None, cost=0.000025):  # fmt: skip
        kappa = Session(day).kappa(i) if i is not None else None
        sent = kappa if sent is None else sent
        received = sent + 600 * MS if received is None else received
        return {
            "run_id": run_id, "session": day.isoformat(), "seq": seq, "kind": kind,
            "model": model, "symbol": SYMBOL, "i": i, "variant": variant,
            "sent_at": instant(sent), "received_at": instant(received), "class": klass,
            "score": score, "usage": {"cost": cost},
        }  # fmt: skip

    def add(self, table, *rows):
        log = ShadowLog(self.permit)
        log.add(table, *rows)
        log.close()

    def quotes(
        self, day: date, ledger, calendar=CALENDAR, background=("50.00", "50.02"), until=None
    ):
        """The ledger, plus a harmless quote a second before every eligible tau and F, so
        that the day passes execution coverage."""
        session = Session(day)
        rows = [(session.tau(i) - SEC, *background) for i in session.eligible_bars]
        rows.append((session.flat - SEC, *background))
        if until:  # the feed goes quiet: no background quote after this time
            rows = [r for r in rows if r[0] <= et_ns(day, until)]
        rows += [(et_ns(day, clock), bid, ask) for clock, bid, ask in ledger]
        rows.sort(key=lambda r: r[0])
        values = []
        for seq, (t, bid, ask) in enumerate(rows):
            bid, ask = Decimal(bid), Decimal(ask)
            values.append((SYMBOL, t, bid, ask, t, seq, 1, 1, bid > 0 and ask >= bid))
        alpaca = next(s for s in calendar if s.day == day)
        for unit in session_units(alpaca, SYMBOLS):
            columns = store.QUOTES if unit.kind == "quotes" else store.BARS
            mine = values if (unit.kind, unit.feed) == ("quotes", "sip") else []
            store.write_table(self.permit, unit.path(self.paths), columns, [mine])
            store.write_json(self.permit, unit.sidecar(self.paths), {"complete": True})

    def alpaca(self, day: date):
        return next(s for s in CALENDAR if s.day == day)

    def after_close(self, day: date):
        """The real job. Every unit already exists, so it downloads nothing."""
        log = ShadowLog(self.permit)
        try:
            return after_close(
                self.permit, self.alpaca(day), CALENDAR, None, log, NOW,
                symbols=SYMBOLS, report=lambda line: None,
            )  # fmt: skip
        finally:
            log.close()

    def unit(self, day: date, kind="quotes", feed="sip") -> Unit:
        return Unit(kind, feed, SYMBOL, day)

    def m2(self, rate="0", **changes):
        body = {"m0_sha256": self.permit.m0.sha256, "cat_per_share": rate} | changes
        document = {"manifest": "M2", "sha256": manifest_hash(body), "body": body}
        (self.root / "manifest" / "M2.json").write_text(json.dumps(document))


def no_b4(news="yes", model_pins=None) -> dict:
    return m0_body(news, model_pins) | {"b4_no_news": {"not_computable": "synthetic"}}
