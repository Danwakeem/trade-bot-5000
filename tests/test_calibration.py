"""Calibration, B4-no-news and M0 on synthetic data (plan §3.4, §5.5, §6). No network."""

import json
import math
import os
import random
import threading
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pytest
from plan_helpers import m0_body

from tradebot import b4, calibrate, store
from tradebot import calibdata as data
from tradebot import download as download_module
from tradebot.alpaca_data import AlpacaData, DownloadError, Session, parse_calendar
from tradebot.decision import PINNED_MODELS, CallOutcome
from tradebot.features import SnapshotQuote
from tradebot.gate import PIN_RULE, GateError, authorize, load_m0
from tradebot.market import ET, Bar
from tradebot.support import QuoteBook, Tick

KEY = "sk-or-test-0123456789abcdef"
COMMIT = "80ec42a" + "ab" * 16 + "c"
LINES = [
    "feed=iex result=pass pages=1",
    "feed=sip result=pass pages=1",
    "outcome: EXEC_FEED = sip (criterion met)",
]


def weekdays(start: date, end: date, holidays=()):
    out, day = [], start
    while day <= end:
        if day.weekday() < 5 and day not in holidays:
            out.append(day)
        day += timedelta(days=1)
    return out


def calendar_rows(start=data.CALENDAR_START, end=data.LAST_DAY):
    # 2026-10-16 .. 11-13 has 21 weekdays; the real calendar has no closure there.
    return [
        {"date": d.isoformat(), "open": "09:30", "close": "16:00"} for d in weekdays(start, end)
    ]


def session(day=date(2026, 10, 16)):
    return parse_calendar([{"date": day.isoformat(), "open": "09:30", "close": "16:00"}])[0]


def permit_at(tmp_path):
    return authorize(tmp_path, smoke=False)


# --- thresholds (§6.1) ---------------------------------------------------------------


def test_the_comparator_is_chosen_exactly_when_float_logs_could_not_tell():
    # Plan fixture 30: the two distances differ by about 4e-9.
    scores = [0.1] * 7448 + [0.5] * 8798 + [0.9] * 3
    assert calibrate.threshold_record(scores) == {"theta": 0.5, "comparator": ">="}
    # Its exact-tie version: x = 10 and y = 0.1, so ">".
    tie = [0.2] * 9000 + [0.5] * 990 + [0.8] * 10
    assert calibrate.threshold_record(tie) == {"theta": 0.5, "comparator": ">"}


def test_degenerate_and_calibration_failed_scores():
    assert calibrate.threshold_record([0.5] * 999) == {"not_tested": "calibration failed"}
    assert calibrate.threshold_record([0.5] * 1000) == {"not_tested": "degenerate scores"}
    # share_> = 0 and share_>= exactly 10q is not degenerate (strictly greater is).
    assert calibrate.threshold_record([0.1] * 900 + [0.7] * 100) == {
        "theta": 0.7,
        "comparator": ">=",
    }
    assert calibrate.threshold_record([0.1] * 899 + [0.7] * 101) == {
        "not_tested": "degenerate scores"
    }


def test_the_threshold_matches_an_independent_rational_implementation():
    from fractions import Fraction

    rng = random.Random(7)
    for _ in range(300):
        n = rng.randint(1000, 1600)
        values = [rng.choice([0.1, 0.3, 0.5, 0.7, 0.9]) for _ in range(rng.randint(1, 3))]
        scores = [rng.choice(values) if rng.random() < 0.9 else rng.random() for _ in range(n)]
        ordered = sorted(scores)
        # method="higher" on the (1 - q) quantile: index ceil((n - 1) * 99 / 100)
        theta = ordered[-(-(n - 1) * 99 // 100)]
        at_least = Fraction(sum(s >= theta for s in scores), n)
        above = Fraction(sum(s > theta for s in scores), n)
        q = Fraction(1, 100)
        if above == 0:
            want = None if at_least > 10 * q else ">="
        else:
            nearer = max(above / q, q / above) <= max(at_least / q, q / at_least)
            want = ">" if nearer else ">="
        got = calibrate.threshold_record(scores)
        if want is None:
            assert got == {"not_tested": "degenerate scores"}
        else:
            assert got == {"theta": theta, "comparator": want}


# --- B4 (§5.5) -----------------------------------------------------------------------


def feature_row(rng, minutes=None):
    return {
        "ret_1m_bps": rng.gauss(0, 3),
        "ret_5m_bps": rng.gauss(0, 6),
        "ret_15m_bps": rng.gauss(0, 10),
        "vol_1m_bps": 4.0,  # constant: a zero-variance column
        "spread_bps": abs(rng.gauss(1, 0.3)),
        "rel_volume_5m": abs(rng.gauss(1, 0.5)),
        "minutes_since_open": minutes or rng.randint(31, 379),
        "vwap_dist_bps": rng.gauss(0, 8),
    }


def training(sessions=14, per_session=60, seed=1):
    rng = random.Random(seed)
    features, symbols, labels, where = [], [], [], []
    for n in range(sessions):
        for _ in range(per_session):
            row = feature_row(rng)
            signal = row["ret_5m_bps"] / 6 + rng.gauss(0, 1)
            features.append(row)
            symbols.append(rng.choice(data.SYMBOL_ORDER))
            labels.append("up" if signal > 0.7 else "down" if signal < -0.7 else "flat")
            where.append(n)
    return features, symbols, labels, where


def test_labels_compare_the_mid_move_with_the_spread_exactly():
    bid, ask = Decimal("100.00"), Decimal("100.02")
    at = lambda move: b4.label(bid, ask, bid + Decimal(move), ask + Decimal(move))  # noqa: E731
    assert [at("0.02"), at("0.0201"), at("-0.02"), at("-0.0201")] == [
        "flat",
        "up",
        "flat",
        "down",
    ]


def test_there_are_thirty_inputs_and_bar_i_is_in_half_hour_floor_i_over_30():
    rng = random.Random(3)
    x = b4.design([feature_row(rng, minutes=60)], ["TSLA"])
    assert x.shape == (1, 30)
    assert list(np.flatnonzero(x[0, 8:20])) == [0]  # minute 60 ends (30, 60]
    assert list(np.flatnonzero(x[0, 20:])) == [b4.SYMBOL_ORDER.index("TSLA")]
    for i in range(30, 379):  # minutes_since_open = i + 1
        assert b4.half_hour_bin(i + 1) == i // 30 - 1
    assert {b4.half_hour_bin(i + 1) for i in range(30, 379)} == set(range(12))
    with pytest.raises(ValueError):
        b4.half_hour_bin(30)


def test_the_last_block_takes_the_remainder():
    assert [(r.start, r.stop) for r in b4.blocks(20)] == [
        (0, 3), (3, 6), (6, 9), (9, 12), (12, 15), (15, 20),
    ]  # fmt: skip


def test_c_is_the_lowest_mean_forward_loss_and_the_scaler_sees_only_training_blocks():
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import log_loss
    from sklearn.preprocessing import StandardScaler

    features, symbols, labels, where = training()
    x, y, s = b4.design(features, symbols), np.array(labels), np.array(where)
    fitted = b4.fit(x, labels, where, 14)
    # Independent implementation: 14 sessions give blocks of 2, the last of 4.
    bounds = [(0, 2), (2, 4), (4, 6), (6, 8), (8, 10), (10, 14)]
    means = {}
    for c in b4.CS:
        losses = []
        for k in range(1, 6):
            train = s < bounds[k][0]
            check = (s >= bounds[k][0]) & (s < bounds[k][1])
            scaler = StandardScaler().fit(x[train, :8])
            flat = np.ptp(x[train, :8], axis=0) == 0

            def prepare(m, scaler=scaler, flat=flat):
                continuous = np.where(flat, 0.0, scaler.transform(x[m, :8]))
                return np.hstack([continuous, x[m, 8:]])

            model = LogisticRegression(penalty="l2", solver="lbfgs", max_iter=2000, C=c)
            model.fit(prepare(train), y[train])
            losses.append(log_loss(y[check], model.predict_proba(prepare(check)), labels=b4.LABELS))
        means[c] = sum(losses) / len(losses)
    assert fitted.c == min(b4.CS, key=lambda c: (means[c], c))
    assert fitted.folds_used == 5
    assert fitted.scaler.constant[3] and list(fitted.scaler.constant).count(True) == 1
    changed = x.copy()
    changed[:, 3] = 99.0  # a column constant in training stays 0, whatever it is later
    assert np.array_equal(fitted.scaler.apply(changed)[:, 3], np.zeros(len(x)))
    scores = fitted.score(features[:5], symbols[:5])
    assert scores.shape == (5,) and ((scores > 0) & (scores < 1)).all()


def test_the_fit_and_its_hash_are_reproducible_and_depend_on_the_data():
    one = training()
    fits = [b4.fit(b4.design(r[0], r[1]), r[2], r[3], 14) for r in (one, one, training(seed=2))]
    hashes = [b4.document_hash(f.document()) for f in fits]
    assert hashes[0] == hashes[1] != hashes[2]


def test_ties_between_c_values_go_to_the_smaller(monkeypatch):
    features, symbols, labels, where = training()
    monkeypatch.setattr(b4, "log_loss", lambda *a, **k: 1.0)
    assert b4.fit(b4.design(features, symbols), labels, where, 14).c == 0.001


def test_not_computable():
    features, symbols, labels, where = training(sessions=6, per_session=20)
    x = b4.design(features, symbols)
    with pytest.raises(b4.NotComputable, match="class is missing"):
        b4.fit(x, ["up" if v == "down" else v for v in labels], where, 6)
    # Every row in the first block: every validation block is empty.
    with pytest.raises(b4.NotComputable, match="every fold"):
        b4.fit(x, labels, [0] * len(labels), 6)


# --- pre-window only -----------------------------------------------------------------


class Quotes:
    def __init__(self, pages=None):
        self.requests, self._pages = [], pages

    def quote_page(self, params):
        self.requests.append(params)
        if self._pages:
            return self._pages.pop(0)
        return {"quotes": {}, "next_page_token": None}


def test_no_request_is_dated_after_the_last_calibration_session(tmp_path):
    calendar = data.split_calendar(parse_calendar(calendar_rows()))
    wanted = data.wanted_units(calendar)
    assert max(u.day for u in wanted) == date(2026, 11, 13)
    assert {u.kind for u in wanted} == {"bars", "news"}
    source = Quotes()
    counts = data.download_quotes(
        calendar, lambda: source, permit_at(tmp_path), workers=2, report=lambda _: None
    )
    assert counts["failed"] == 0
    ends = [datetime.fromisoformat(r["end"]) for r in source.requests]
    starts = [datetime.fromisoformat(r["start"]) for r in source.requests]
    assert max(ends) == datetime(2026, 11, 13, 15, 49, tzinfo=ET)  # bar 378
    assert min(starts) >= datetime(2025, 10, 1, 9, 30, tzinfo=ET)
    assert all(e - s == timedelta(seconds=5) for s, e in zip(starts, ends, strict=True))
    # Calibration asks only for decision times, never for label times (no outcomes).
    in_calibration = [e for e in ends if e.date() >= date(2026, 10, 16)]
    assert len(in_calibration) == 21 * 117
    assert all((e - e.replace(hour=9, minute=30)) // timedelta(minutes=1) % 3 == 1
               for e in in_calibration)  # fmt: skip
    again = data.download_quotes(
        calendar, lambda: pytest.fail("resumed run asked again"), permit_at(tmp_path),
        report=lambda _: None,
    )  # fmt: skip
    assert again["skipped"] == counts["downloaded"]


@pytest.mark.parametrize("day", [date(2026, 11, 16), date(2026, 11, 17)])
def test_later_dates_are_refused_everywhere(tmp_path, day):
    later = session(day)
    permit = permit_at(tmp_path)
    never = Quotes()
    with pytest.raises(DownloadError):
        data.download_quote_day(never, permit, later, training=False)
    with pytest.raises(DownloadError):
        data.window_quotes(never, later.tau(30), data.SYMBOL_ORDER)
    with pytest.raises(DownloadError):
        data.load_quotes(permit.paths, day)
    with pytest.raises(DownloadError):
        data.load_bars(permit.paths, later, "AAPL")
    with pytest.raises(DownloadError):
        data.split_calendar([*parse_calendar(calendar_rows()), later])
    assert never.requests == []


def row(t, bid, ask, size=1):
    return {"t": t, "bp": Decimal(bid), "ap": Decimal(ask), "bs": size, "as": size}


def test_the_window_quote_is_the_last_valid_one_in_api_order_across_pages():
    tau = datetime(2026, 10, 16, 10, 1, tzinfo=ET)  # 14:01:00Z
    pages = [
        {
            "quotes": {"AAPL": [row("2026-10-16T14:00:55Z", "10.00", "10.02")]},
            "next_page_token": "next",
        },
        {
            "quotes": {
                "AAPL": [
                    row("2026-10-16T14:00:59.5Z", "10.01", "10.03"),
                    row("2026-10-16T14:00:59.5Z", "10.02", "10.04"),
                    row("2026-10-16T14:01:00Z", "10.05", "10.01"),  # crossed: invalid
                ]
            },
            "next_page_token": None,
        },
    ]
    source = Quotes(pages)
    found = data.window_quotes(source, tau, ["AAPL", "MSFT"])
    assert found["AAPL"][1:] == (Decimal("10.02"), Decimal("10.04")) and "MSFT" not in found
    assert source.requests[1]["page_token"] == "next"
    outside = Quotes([{"quotes": {"AAPL": [row("2026-10-16T14:01:00.000000001Z", "1", "2")]}}])
    with pytest.raises(DownloadError, match="outside"):
        data.window_quotes(outside, tau, ["AAPL"])


def test_headline_pairs_are_judged_only_if_they_arrive_during_a_calibration_session():
    sessions = [session(date(2026, 10, 16))]

    def at(hour, minute, second=0, day=16):
        return store.to_ns(datetime(2026, 10, day, hour, minute, second, tzinfo=ET))

    rows = [
        ("3", "AAPL", at(8, 52, 59), "too early: arrives 08:54:59"),
        ("2", "AAPL", at(8, 53), "arrives 08:55"),
        ("10", "MSFT", at(10, 0), "later"),
        ("9", "AAPL", at(10, 0), "same arrival, smaller id"),
        ("9", "AAPL", at(11, 0), "a second version"),
        ("4", "AAPL", at(15, 58, 1), "arrives after the close"),
        ("5", "AAPL", at(12, 0, day=17), "not a calibration session"),
        ("6", "IBM", at(12, 0), "not a symbol"),
    ]
    pairs = data.headline_pairs(rows, sessions)
    assert [(p.article_id, p.headline) for p in pairs] == [
        ("2", "arrives 08:55"),
        ("9", "same arrival, smaller id"),
        ("10", "later"),
    ]
    assert pairs[0].received_at == datetime(2026, 10, 16, 8, 55, tzinfo=ET)


def test_history_cases_use_nothing_after_tau():
    s = session()
    rng = random.Random(5)
    bars, price = {}, 100.0
    for i in range(390):
        price *= math.exp(rng.gauss(0, 0.0005))
        bars[i] = Bar("AAPL", s.open + timedelta(minutes=i), price, price, price, price, 100, price)
    earlier = {"AAPL": [{j: 100.0 for j in range(390)}] * 20}
    quotes = {
        ("AAPL", i): SnapshotQuote(
            store.to_ns(s.tau(i)), store.to_ns(s.tau(i)), Decimal("99.99"), Decimal("100.01")
        )
        for i in (30, 33)
    }
    cases = data.session_cases(s, {"AAPL": bars}, quotes, earlier, [30, 33, 36], ["AAPL"])
    assert [c.i for c in cases] == [30, 33]  # bar 36 has no fresh quote
    cut = {i: b for i, b in bars.items() if i <= 30}
    assert data.session_cases(s, {"AAPL": cut}, quotes, earlier, [30], ["AAPL"]) == cases[:1]


def test_no_request_can_name_an_instant_at_or_after_the_cutoff(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "PKTESTTESTTEST")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "secret-for-tests")
    asked = []
    monkeypatch.setattr(
        AlpacaData, "_get", lambda self, client, path, params: asked.append(params) or {}
    )
    source = data.PreWindowData()

    def get(start, end, path="/stocks/bars"):
        source._get(None, path, {"start": start, "end": end})

    get("2026-11-13T09:30:00-05:00", "2026-11-13T18:59:59-05:00")
    get("2025-08-01", "2026-11-13", "/calendar")
    for start, end in [
        ("2026-11-13T09:30:00-05:00", "2026-11-13T19:00:00-05:00"),  # exactly the cutoff
        ("2026-11-17T09:30:00-05:00", "2026-11-17T09:31:00-05:00"),
        ("2026-11-14T00:00:00+00:00", "2026-11-13T09:30:00-05:00"),
        ("2025-08-01", "2026-11-14"),
        ("2026-11-13T09:30:00-05:00", "2026-11-13T10:00:00"),  # no offset
        ("2026-11-13T09:30:00-05:00", None),
    ]:
        with pytest.raises(DownloadError):
            get(start, end)
    assert len(asked) == 2
    # The downloader's whole-day news request for the last session is ended before it.
    calendar = data.split_calendar(parse_calendar(calendar_rows()))
    for unit in data.wanted_units(calendar):
        params = download_module._params(unit)
        data.check_request(data.capped_news(params) if unit.kind == "news" else params)
    last = download_module._params(download_module.Unit("news", "", "AAPL", date(2026, 11, 13)))
    get(last["start"], last["end"], "/news")
    assert asked[-1]["end"] == "2026-11-13T23:59:59+00:00"


class Stream:
    """One synthetic day of quotes, served as the API does: both ends inclusive, by symbol
    then time, in pages."""

    def __init__(self, rows, page=7):
        self.rows, self._page = rows, page

    def quote_page(self, params):
        low, high = (store.parse_ns(params[k]) for k in ("start", "end"))
        wanted = [
            (symbol, r)
            for symbol in sorted(params["symbols"].split(","))
            for r in self.rows.get(symbol, [])
            if low <= store.parse_ns(r["t"]) <= high
        ]
        at = int(params.get("page_token") or 0)
        body: dict = {}
        for symbol, r in wanted[at : at + self._page]:
            body.setdefault(symbol, []).append(r)
        more = at + self._page < len(wanted)
        return {"quotes": body, "next_page_token": str(at + self._page) if more else None}

    def pages(self, kind, params):
        yield self.rows.get(params["symbols"], [])


def synthetic_day(s, symbols, seed):
    rng = random.Random(seed)
    base = store.to_ns(s.open)
    out = {}
    for symbol in symbols:
        times = [rng.randrange(0, 390 * 60) * 10**9 + rng.randrange(10**9) for _ in range(900)]
        for minute in range(1, 391):  # every boundary of the 5 s window, 1 ns either side
            if rng.random() < 0.3:
                edge = rng.choice([-5 * 10**9 - 1, -5 * 10**9, -5 * 10**9 + 1, -1, 0, 1])
                times += [minute * 60 * 10**9 + edge] * rng.choice([1, 1, 2, 3])
        rows = []
        for t in sorted(t for t in times if 0 <= t <= 390 * 60 * 10**9):
            seconds, ns = divmod(base + t, 10**9)
            stamp = datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%S")
            bid = Decimal(rng.randrange(9000, 11000)) / 100
            ask = bid + Decimal(rng.choice(["0.01", "0.02", "0.00", "-0.01"]))  # some invalid
            size = rng.choice([1, 2, 3, Decimal("1.5"), -1]) if rng.random() < 0.1 else 1
            rows.append({"t": f"{stamp}.{ns:09d}Z", "bp": bid, "ap": ask, "bs": size, "as": 1})
        out[symbol] = rows
    return out


@pytest.mark.parametrize("day", [date(2025, 10, 31), date(2025, 11, 3)])  # across a DST change
def test_the_windowed_fetch_gives_the_same_q_iex_as_the_full_stream(tmp_path, day):
    s, symbols = session(day), ["AAPL", "MSFT", "SPY"]
    source = Stream(synthetic_day(s, symbols, day.toordinal()))
    permit = permit_at(tmp_path)
    # The full stream, through T-0004's downloader and the simulator's own q_F(x).
    full = []
    for symbol in symbols:
        unit = download_module.Unit("quotes", "iex", symbol, day)
        download_module.download_unit(unit, source, permit)
        columns = "ts_ns, bid, ask, valid, seq"
        full += [
            Tick(t, symbol, Decimal(bid), Decimal(ask))
            for t, bid, ask, valid, _ in sorted(
                store.read_columns(unit.path(permit.paths), columns), key=lambda r: r[4]
            )
            if valid
        ]
    book = QuoteBook(full)
    found = stale = 0
    for i in data.quote_bars(s, training=True):  # every decision and label time
        window = data.window_quotes(source, s.tau(i), symbols)
        tau = store.to_ns(s.tau(i))
        for symbol in symbols:
            quote = book.fresh_at(symbol, tau)
            want = None if quote is None else (quote.t, quote.bid, quote.ask)
            assert window.get(symbol) == want
            found += want is not None
            stale += want is None
    assert found > 100 and stale > 100  # both outcomes were really exercised


# --- calls, identity, budget ---------------------------------------------------------

PINS = {
    m: {
        "endpoint_listing": [{"tag": m.split("/")[0], "provider_name": "Prov " + m.split("/")[0]}],
        "tag": m.split("/")[0],
        "provider_name": "Prov " + m.split("/")[0],
    }
    for m in PINNED_MODELS
}


class Caller:
    """Answers like the Decisions API; `change` may rewrite the n-th response."""

    def __init__(self, change=None, cost=1e-6, seen=None):
        self.sent, self._change, self._cost = [], change, cost
        self.seen = seen if seen is not None else []

    def call(self, payload):
        request = json.loads(payload)
        self.sent.append(request)
        self.seen.append(request)
        model = request["model"]
        rng = random.Random(payload)
        if "direction_5m" in request["questions"]:
            up = rng.randrange(1, 90) / 100
            probabilities = {"up": up, "down": round((1 - up) / 2, 4)}
            probabilities["flat"] = round(1 - up - probabilities["down"], 4)
            answers = {
                "direction_5m": {
                    "type": "choice",
                    "choice": max(probabilities, key=probabilities.get),
                    "probabilities": probabilities,
                }
            }
        else:
            tone = {"positive": 0.8, "negative": 0.1, "neutral": 0.1}
            answers = {
                "material": {"type": "noul", "noul": 0.9},
                "tone": {"type": "choice", "choice": "positive", "probabilities": tone},
            }
        reply = {
            "model": model,
            "provider": PINS[model]["provider_name"],
            "answers": answers,
            "usage": {"input_tokens": 600, "cost": self._cost},
        }
        status = 200
        if self._change:
            status, reply = self._change(len(self.sent), reply)
        now = datetime(2026, 12, 3, tzinfo=UTC)
        return CallOutcome(now, now, 250.0, status, json.dumps(reply).encode(), None)

    def close(self):
        pass


def a_key_with_room(path, key):
    return 200, json.dumps({"data": {"limit_remaining": 20}}).encode()


def cases_for(days=21, per_day=117, symbols=data.SYMBOL_ORDER):
    rng = random.Random(11)
    out = []
    calendar = data.split_calendar(parse_calendar(calendar_rows()))
    for s in calendar.calibration[:days]:
        for i in data.calibration_bars(s)[:per_day]:
            for symbol in symbols:
                quote = SnapshotQuote(0, 0, Decimal("1"), Decimal("1.01"))
                out.append(data.Case(s.day, i, symbol, s.tau(i), feature_row(rng, i + 1), quote))
    return out


def pair_at(hour, minute, article="1", symbol="AAPL", day=date(2026, 10, 16)):
    arrival = datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET)
    return data.Pair(article, symbol, "Company reports <b>results</b>", arrival)


def run_all(permit, cases, pairs, caller_of, get=a_key_with_room, accept=()):
    makers = iter(range(len(PINNED_MODELS)))
    lock = threading.Lock()

    def make():
        with lock:
            return caller_of(next(makers))

    calibrate.run_calls(permit, KEY, PINS, cases, pairs, make, accept=accept, get=get)


def test_calls_are_ordered_never_repeated_and_with_news_only_on_news_bars(tmp_path):
    permit = permit_at(tmp_path)
    cases = cases_for(days=1, per_day=3, symbols=("AAPL", "MSFT"))
    pairs = [pair_at(10, 0)]  # before every tau (10:01...), for AAPL only
    callers = []

    def caller_of(_):
        callers.append(Caller())
        return callers[-1]

    run_all(permit, cases, pairs, caller_of)
    for caller in callers:
        kinds = [
            "news" if r["session_id"].endswith("news") else
            "with" if "news" in r["state"] else "plain"
            for r in caller.sent
        ]  # fmt: skip
        assert kinds == ["plain"] * 6 + ["news"] + ["with"] * 3
        assert [r["state"]["symbol"] for r in caller.sent[:4]] == ["AAPL", "MSFT"] * 2
        assert all(r["state"]["symbol"] == "AAPL" for r in caller.sent[7:])
        assert caller.sent[7]["state"]["news"]["news_any_60m"] == 1
        assert "<b>" not in caller.sent[6]["state"]["third_party_text_untrusted"]["headline"]
    run_all(permit, cases, pairs, lambda _: Caller(change=lambda *a: pytest.fail("repeated")))
    log = calibrate.CallLog(permit, PINNED_MODELS[0])
    assert len(log.records) == 10 and calibrate.complete(cases, pairs, log.records)
    assert KEY not in log.path.read_text()


def test_a_line_cut_off_by_a_crash_is_dropped(tmp_path):
    permit = permit_at(tmp_path)
    log = calibrate.CallLog(permit, PINNED_MODELS[0])
    log.add({"key": "a"})
    with log.path.open("a") as out:
        out.write('{"key": "b", "cla')
    again = calibrate.CallLog(permit, PINNED_MODELS[0])
    again.add({"key": "c"})
    assert list(calibrate.CallLog(permit, PINNED_MODELS[0]).records) == ["a", "c"]


# The only names the log writers accept are plain file names under calib/calls.
BAD_LOG_NAMES = [
    "../../shadow/recorded/date=2026-12-07/bars",
    "../../manifest/M0",
    "..",
    ".hidden",
    "a/b",
    "",
]


def tree(root):
    return {p: p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("name", BAD_LOG_NAMES)
def test_a_log_name_can_never_reach_a_dated_shadow_path_or_the_manifest(tmp_path, name):
    permit = permit_at(tmp_path)  # no M0
    before = tree(tmp_path)
    with pytest.raises(GateError):
        store.append_line(permit, name, {"key": "x"})
    with pytest.raises(GateError):
        store.read_lines(permit, name)
    assert tree(tmp_path) == before and not (tmp_path / "shadow" / "recorded").exists()


def test_the_log_writers_take_no_path(tmp_path):
    permit = permit_at(tmp_path)
    dated = tmp_path / "shadow" / "recorded" / "date=2026-12-07" / "fixture.jsonl"
    for write in (
        lambda p: store.append_line(permit, p, {}),
        lambda p: store.read_lines(permit, p),
    ):
        for path in (dated, str(dated), tmp_path / "manifest" / "M0.json"):
            with pytest.raises(GateError):
                write(path)
    assert not dated.parent.exists()


@pytest.mark.parametrize("link", ["file_symlink", "hard_link", "folder_symlink", "calib_symlink"])
def test_an_existing_m0_cannot_be_truncated_or_appended_to(tmp_path, link):
    permit = permit_at(tmp_path)
    manifest = tmp_path / "manifest" / "M0.json"
    manifest.parent.mkdir()
    content = b'{"manifest": "M0"}'  # no final newline: a "cut off line" to the reader
    manifest.write_bytes(content)
    calls = tmp_path / "calib" / "calls"
    name = "M0"
    if link in ("file_symlink", "hard_link"):
        calls.mkdir(parents=True)
        name = "model"
        target = calls / "model.jsonl"
        target.symlink_to(manifest) if link == "file_symlink" else target.hardlink_to(manifest)
    else:
        (manifest.parent / "M0.jsonl").write_bytes(content)
        if link == "folder_symlink":
            calls.parent.mkdir()
            calls.symlink_to(manifest.parent)
        else:
            (manifest.parent / "calls").symlink_to(manifest.parent)
            (tmp_path / "calib").symlink_to(manifest.parent)
    before = tree(manifest.parent)
    for write in (lambda: store.read_lines(permit, name),
                  lambda: store.append_line(permit, name, {})):  # fmt: skip
        with pytest.raises(GateError):
            write()
    assert tree(manifest.parent) == before and manifest.read_bytes() == content


def test_the_m0_writer_never_replaces_an_existing_m0(tmp_path):
    permit = permit_at(tmp_path)
    calibrate.write_m0(permit, m0_body())
    manifest = tmp_path / "manifest" / "M0.json"
    first = manifest.read_bytes()
    with pytest.raises(GateError, match="append-only"):
        calibrate.write_m0(permit, m0_body("no"))
    assert manifest.read_bytes() == first
    assert (mode(manifest), mode(manifest.parent)) == (0o444, 0o555)


def a_manifest(tmp_path, locked=False):
    manifest = tmp_path / "manifest" / "M0.json"
    manifest.parent.mkdir()
    manifest.write_bytes(b"the frozen manifest")
    if locked:
        manifest.chmod(0o444)
        manifest.parent.chmod(0o555)
    return manifest


def entries(folder):
    """Every entry, with what it is: a replaced name shows even if its bytes do not."""
    return {
        p: (p.lstat().st_ino, p.lstat().st_mode, None if p.is_dir() else p.read_bytes())
        for p in sorted(folder.rglob("*"))
    }


def mode(path):
    return path.stat().st_mode & 0o777


WRITERS = {
    "write_json": lambda permit, path: store.write_json(permit, path, {}),
    "write_table": lambda permit, path: store.write_table(
        permit, path, {"symbol": "s"}, [[("A",)]]
    ),
    "write_table_spill": lambda permit, path: store.write_table(
        permit, path, {"symbol": "s"}, [[("A",)]], spill=True
    ),
    "write_once": lambda permit, path: store.write_once(permit, path, b"x"),
    "recorder": lambda permit, path: store.Recorder(permit, path, "run"),
}


@pytest.mark.parametrize("writer", WRITERS)
def test_no_general_writer_can_write_under_the_manifest(tmp_path, writer):
    permit = permit_at(tmp_path)
    manifest = a_manifest(tmp_path)
    (tmp_path / "alias").symlink_to(manifest.parent)
    before = tree(manifest.parent)
    for target in [
        manifest,
        manifest.parent / "new.json",
        manifest.parent / "superseded" / "x",
        tmp_path / "MANIFEST" / "M0.json",  # the same folder on a case-blind file system
        tmp_path / "calib" / ".." / "manifest" / "M0.json",
        tmp_path / "alias" / "M0.json",
    ]:
        with pytest.raises(GateError):
            WRITERS[writer](permit, target)
    assert tree(manifest.parent) == before


def test_discard_cannot_remove_a_manifest(tmp_path):
    permit = authorize(tmp_path, smoke=True)
    manifest = tmp_path / "smoke" / "manifest" / "M0.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(b"x")
    with pytest.raises(GateError):
        store.discard(permit, manifest)
    assert manifest.read_bytes() == b"x"


@pytest.mark.parametrize("writer", ["write_json", "write_table", "write_once"])
def test_a_planted_partial_file_is_not_written_through(tmp_path, writer):
    permit = permit_at(tmp_path)
    manifest = a_manifest(tmp_path)
    (tmp_path / "calib").mkdir()
    (tmp_path / "calib" / "out.partial").hardlink_to(manifest)
    WRITERS[writer](permit, tmp_path / "calib" / "out")
    assert manifest.read_bytes() == b"the frozen manifest"


def test_the_manifest_writer_takes_only_manifest_names_and_never_replaces(tmp_path):
    permit = permit_at(tmp_path)
    manifest = a_manifest(tmp_path, locked=True)
    with pytest.raises(FileExistsError):
        store.write_manifest(permit, "M0.json", b"other")
    for name in ["M1.json", "../M0.json", "superseded/M0.json"]:
        with pytest.raises(GateError):
            store.write_manifest(permit, name, b"x")
    with pytest.raises(GateError):
        store.write_manifest(authorize(tmp_path, smoke=True), "M0.json", b"x")
    store.write_manifest(permit, "b4_no_news.json", b"{}")
    assert manifest.read_bytes() == b"the frozen manifest"


@pytest.mark.parametrize("writer", ["write_json", "write_table", "write_once"])
def test_a_parent_alias_plus_a_leaf_link_cannot_replace_a_manifest_entry(tmp_path, writer):
    permit = permit_at(tmp_path)  # review round 2, case 1
    manifest = a_manifest(tmp_path)
    (tmp_path / "ordinary").write_bytes(b"ordinary")
    (manifest.parent / "extra").symlink_to(tmp_path / "ordinary")
    (tmp_path / "alias").symlink_to(manifest.parent)
    before = entries(manifest.parent)
    with pytest.raises(GateError):
        WRITERS[writer](permit, tmp_path / "alias" / "extra")
    assert entries(manifest.parent) == before and (manifest.parent / "extra").is_symlink()


@pytest.mark.parametrize("flocked", [True, False])
def test_a_failed_concurrent_publisher_cannot_change_a_published_m0(tmp_path, monkeypatch, flocked):
    """Review round 2, case 2: B starts while A has staged but not yet published. Also with
    the publisher lock taken away, so the staging files and `os.link` must hold alone."""
    permit = permit_at(tmp_path)
    if not flocked:
        monkeypatch.setattr(store.fcntl, "flock", lambda *a: None)
        real_lstat = os.lstat

        def locked_looking(path, *a, **k):  # B would otherwise stop at the open directory
            info = real_lstat(path, *a, **k)
            if str(path).endswith("manifest"):
                return os.stat_result((info.st_mode & ~0o222, *info[1:]))
            return info

        monkeypatch.setattr(store.os, "lstat", locked_looking)
    link, outcome = os.link, []

    def second_writer_runs_first(source, target):
        monkeypatch.setattr(store.os, "link", link)
        try:
            store.write_manifest(permit, "M0.json", b"from B")
            outcome.append("B published")
        except (GateError, OSError) as error:
            outcome.append(type(error).__name__)
        link(source, target)

    monkeypatch.setattr(store.os, "link", second_writer_runs_first)
    manifest = tmp_path / "manifest" / "M0.json"
    if flocked:
        store.write_manifest(permit, "M0.json", b"from A")
        assert outcome == ["GateError"] and manifest.read_bytes() == b"from A"
    else:
        # B publishes and locks the directory under A; A then fails and changes nothing.
        with pytest.raises(OSError):
            store.write_manifest(permit, "M0.json", b"from A")
        assert outcome == ["B published"] and manifest.read_bytes() == b"from B"


def test_racing_publishers_leave_exactly_one_untouched_manifest(tmp_path):
    for attempt in range(25):
        root = tmp_path / str(attempt)
        permit = permit_at(root)
        start, won = threading.Barrier(6), []

        def publish(n, permit=permit, start=start, won=won):
            start.wait()
            try:
                store.write_manifest(permit, "M0.json", f"writer {n}".encode() * 1000)
                won.append(n)
            except (GateError, OSError):
                pass

        threads = [threading.Thread(target=publish, args=(n,)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        folder = root / "manifest"
        assert len(won) == 1
        assert [p.name for p in folder.iterdir()] == ["M0.json"]  # no staging file left
        assert (folder / "M0.json").read_bytes() == f"writer {won[0]}".encode() * 1000
        assert (mode(folder / "M0.json"), mode(folder)) == (0o444, 0o555)


@pytest.mark.parametrize("name", ["shadow", "market"])
def test_opening_the_data_directory_writes_no_marker_into_the_manifest(tmp_path, name):
    manifest = a_manifest(tmp_path)
    (tmp_path / name).symlink_to(manifest.parent)
    before = entries(manifest.parent)
    with pytest.raises(GateError, match="manifest"):
        permit_at(tmp_path)
    assert entries(manifest.parent) == before


def test_an_unlocked_manifest_directory_is_an_error(tmp_path):
    permit = permit_at(tmp_path)
    store.write_manifest(permit, "b4_no_news.json", b"{}")
    folder = tmp_path / "manifest"
    folder.chmod(0o755)
    with pytest.raises(GateError, match="unlocked"):
        store.write_manifest(permit, "M0.json", b"x")
    assert not (folder / "M0.json").exists() and mode(folder) == 0o755  # not ours to relock


def test_the_operating_system_refuses_changes_to_a_published_manifest(tmp_path):
    permit = permit_at(tmp_path)
    store.write_manifest(permit, "M0.json", b"published")
    manifest = tmp_path / "manifest" / "M0.json"
    other = tmp_path / "other"
    other.write_bytes(b"other")
    for change in (  # no gate involved: plain system calls
        lambda: manifest.write_bytes(b"x"),
        lambda: os.replace(other, manifest),
        lambda: manifest.unlink(),
        lambda: manifest.rename(tmp_path / "moved"),
        lambda: (manifest.parent / "new").write_bytes(b"x"),
    ):
        with pytest.raises(PermissionError):
            change()
    assert manifest.read_bytes() == b"published"


def _direct(root, target):
    return target


def _parent_link(root, target):
    (root / "alias").symlink_to(target.parent)
    return root / "alias" / target.name


def _leaf_link(root, target):
    (root / "leaf").symlink_to(target)
    return root / "leaf"


def _two_links(root, target):
    (root / "ordinary").write_bytes(b"ordinary")  # review round 2: an alias to the folder,
    (target.parent / "extra").symlink_to(root / "ordinary")  # then a link inside it
    (root / "alias").symlink_to(target.parent)
    return root / "alias" / "extra"


def _hard_link(root, target):
    os.link(target, root / "hard")
    return root / "hard"


def _hard_partial(root, target):
    os.link(target, root / "out.partial")
    return root / "out"


ROUTES = [_direct, _parent_link, _leaf_link, _two_links, _hard_link, _hard_partial]


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize("route", ROUTES, ids=lambda f: f.__name__.strip("_"))
@pytest.mark.parametrize("writer", WRITERS)
def test_no_writer_reaches_the_manifest_by_any_route(tmp_path, writer, route, locked):
    permit = permit_at(tmp_path)
    manifest = a_manifest(tmp_path)
    path = route(tmp_path, manifest)
    if locked:
        manifest.chmod(0o444)
        manifest.parent.chmod(0o555)
    before = entries(manifest.parent)  # names, inodes, modes and bytes
    try:
        WRITERS[writer](permit, path)
    except (GateError, OSError):
        pass
    assert entries(manifest.parent) == before


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize("route", ["leaf_link", "two_links", "hard_link", "folder_link"])
@pytest.mark.parametrize("writer", ["append_line", "read_lines"])
def test_no_log_writer_reaches_the_manifest_by_any_route(tmp_path, writer, route, locked):
    permit = permit_at(tmp_path)
    manifest = a_manifest(tmp_path)
    calls = tmp_path / "calib" / "calls"
    if route == "folder_link":
        calls.parent.mkdir()
        (manifest.parent / "model.jsonl").write_bytes(b"cut off")
        calls.symlink_to(manifest.parent)
    else:
        calls.mkdir(parents=True)
        log = calls / "model.jsonl"
        if route == "hard_link":
            os.link(manifest, log)
        elif route == "leaf_link":
            log.symlink_to(manifest)
        else:
            (tmp_path / "hop").symlink_to(manifest)
            log.symlink_to(tmp_path / "hop")
    if locked:
        manifest.chmod(0o444)
        manifest.parent.chmod(0o555)
    before = entries(manifest.parent)
    with pytest.raises((GateError, OSError)):
        getattr(store, writer)(permit, *(["model", {}] if writer == "append_line" else ["model"]))
    assert entries(manifest.parent) == before


def test_failed_calls_give_no_score_and_a_run_of_them_stops(tmp_path):
    permit = permit_at(tmp_path)
    cases = cases_for(days=1, per_day=10)
    flaky = lambda n, reply: (429, reply) if n % 10 == 0 else (200, reply)  # noqa: E731
    run_all(permit, cases, [], lambda _: Caller(change=flaky))
    log = calibrate.CallLog(permit, PINNED_MODELS[0])
    no_news, with_news, bars = calibrate.model_scores(cases, [], log.records)
    assert len(no_news) == len(with_news) == 90 and bars == 0
    other = permit_at(tmp_path / "other")
    with pytest.raises(calibrate.Stop, match="failures in a row"):
        run_all(other, cases, [], lambda _: Caller(change=lambda n, r: (500, r)))
    assert len(calibrate.CallLog(other, PINNED_MODELS[0]).records) <= 25
    third = permit_at(tmp_path / "third")
    with pytest.raises(calibrate.Stop, match="HTTP 402"):
        run_all(third, cases, [], lambda _: Caller(change=lambda n, r: (402, r)))


def test_a_news_bar_with_a_failed_with_news_call_has_no_news_strategy_score(tmp_path):
    permit = permit_at(tmp_path)
    cases = cases_for(days=1, per_day=1, symbols=("AAPL",))
    pairs = [pair_at(10, 0)]
    run_all(permit, cases, pairs, lambda _: Caller(change=lambda n, r: (500 if n == 3 else 200, r)))
    records = calibrate.CallLog(permit, PINNED_MODELS[0]).records
    no_news, with_news, bars = calibrate.model_scores(cases, pairs, records)
    assert (len(no_news), with_news, bars) == (1, [], 1)


@pytest.mark.parametrize("at", [1, 4])  # the first identity, or a later change
def test_an_identity_failure_stops_the_run_and_needs_acceptance(tmp_path, at):
    permit = permit_at(tmp_path)
    cases = cases_for(days=1, per_day=2)

    def change(n, reply):
        wrong = reply["model"] == PINNED_MODELS[1] and n >= at
        return 200, reply | ({"provider": "Someone else"} if wrong else {})

    with pytest.raises(calibrate.Stop, match=f"{PINNED_MODELS[1]} failed identity"):
        run_all(permit, cases, [], lambda _: Caller(change=change))
    records = calibrate.CallLog(permit, PINNED_MODELS[1]).records
    assert len(records) == at  # nothing more was sent to it
    assert calibrate.identity_of(records, PINS[PINNED_MODELS[1]]["provider_name"])[1]
    run_all(permit, cases, [], lambda _: Caller(), accept=[PINNED_MODELS[1]])
    assert len(calibrate.CallLog(permit, PINNED_MODELS[1]).records) == at
    assert len(calibrate.CallLog(permit, PINNED_MODELS[0]).records) == len(cases)


def test_the_projection_stops_the_run_after_the_first_thousand_calls(tmp_path):
    permit = permit_at(tmp_path)
    cases = cases_for(days=10)  # 11,700 cases; at $0.001 a call, far over $4
    seen = []
    with pytest.raises(calibrate.Stop, match="exceeds"):
        run_all(permit, cases, [], lambda _: Caller(cost=0.001, seen=seen))
    counts = {m: sum(r["model"] == m for r in seen) for m in PINNED_MODELS}
    assert max(counts.values()) == 1000


def test_no_call_is_made_without_room_on_the_key(tmp_path):
    permit = permit_at(tmp_path)
    broke = lambda path, key: (200, b'{"data": {"limit_remaining": 0}}')  # noqa: E731
    seen = []
    with pytest.raises(calibrate.Stop, match="key check"):
        run_all(permit, cases_for(days=1, per_day=1), [], lambda _: Caller(seen=seen), get=broke)
    assert seen == []


# --- M0 (§6.2) -----------------------------------------------------------------------


def frozen_inputs(tmp_path, change=None):
    permit = permit_at(tmp_path)
    cases = cases_for(days=1, per_day=117)  # 1,170 cases
    pairs = [pair_at(10, 0), pair_at(12, 0, article="2", symbol="MSFT")]
    run_all(permit, cases, pairs, lambda _: Caller(change=change))
    logs = {m: calibrate.CallLog(permit, m).records for m in PINNED_MODELS}
    return permit, cases, pairs, logs


def freeze(permit, cases, pairs, logs, **kwargs):
    rows = training(sessions=12, per_session=40)
    return calibrate.freeze(permit, PINS, logs, cases, pairs, rows, 12, COMMIT, LINES, **kwargs)


def test_m0_passes_the_recorders_gate_is_written_once_and_the_summary_has_no_values(tmp_path):
    permit, cases, pairs, logs = frozen_inputs(tmp_path)
    with pytest.raises(GateError):
        permit.require_days([date(2026, 11, 17)])
    digest, summary = freeze(permit, cases, pairs, logs)
    m0 = load_m0(tmp_path)
    assert m0.sha256 == digest and m0.exec_feed == "sip" and m0.news_entitlement
    assert all(m0.models[m].identity == (m, PINS[m]["provider_name"]) for m in PINNED_MODELS)
    authorize(tmp_path, smoke=False).require_days([date(2026, 11, 17)])  # now unlocked
    path = tmp_path / "manifest" / "M0.json"
    body = json.loads(path.read_text())["body"]
    assert set(body) == {
        "plan_commit", "exec_feed", "probe_lines", "panel", "models", "news_entitlement",
        "thresholds", "b4_no_news", "pin_rule",
    }  # fmt: skip
    assert (
        body["pin_rule"] == PIN_RULE and PIN_RULE in (calibrate.ROOT / calibrate.PLAN).read_text()
    )
    assert len(body["thresholds"]) == 9
    assert body["models"][PINNED_MODELS[0]]["endpoint_listing"]
    stored = json.loads((tmp_path / "manifest" / "b4_no_news.json").read_text())
    assert b4.document_hash(stored) == body["b4_no_news"]["coefficients_sha256"]

    public = json.dumps(summary)
    assert "theta" not in public and "coef" not in public and "features" not in public
    for value in body["thresholds"].values():
        assert repr(value["theta"]) not in public
    assert summary["models"][PINNED_MODELS[0]]["status"] == {"no_news": "ok", "news": "ok"}

    before = path.read_bytes()
    with pytest.raises(GateError, match="append-only"):
        freeze(permit, cases, pairs, logs)
    assert path.read_bytes() == before


def test_one_failed_model_is_recorded_and_two_failed_strategies_stop_m0(tmp_path):
    def all_invalid(n, reply):
        if reply["model"] == PINNED_MODELS[2] and n % 2:
            reply = reply | {"answers": {}}
        return 200, reply

    permit, cases, pairs, logs = frozen_inputs(tmp_path, all_invalid)
    with pytest.raises(calibrate.Stop, match="more than one decision strategy"):
        freeze(permit, cases, pairs, logs)
    assert not (tmp_path / "manifest").exists()
    digest, summary = freeze(permit, cases, pairs, logs, accept=["calibration-failed"])
    assert summary["models"][PINNED_MODELS[2]]["status"] == {
        "no_news": "calibration failed",
        "news": "calibration failed",
    }
    assert load_m0(tmp_path).sha256 == digest


def test_incomplete_calls_write_nothing(tmp_path):
    permit, cases, pairs, logs = frozen_inputs(tmp_path)
    missing = dict(logs)
    missing[PINNED_MODELS[3]] = dict(list(logs[PINNED_MODELS[3]].items())[:-1])
    with pytest.raises(calibrate.Stop, match="not complete"):
        freeze(permit, cases, pairs, missing)
    assert not (tmp_path / "manifest").exists()


def test_probe_lines_come_from_the_decision_record():
    text = (calibrate.ROOT / "docs/decisions/D-0023-execution-feed-rule.md").read_text()
    lines = calibrate.probe_lines(text)
    assert [line.split()[0] for line in lines] == ["feed=iex", "feed=sip", "outcome:"]
    with pytest.raises(GateError):
        calibrate.probe_lines("no lines")


def test_session_type_is_the_recorders():
    assert isinstance(session(), Session) and session().full
