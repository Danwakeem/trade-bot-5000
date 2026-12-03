"""Pre-window data for calibration and B4 training (plan §1.2, §2, §5.5, §6.1).

Nothing dated after the last calibration session is ever requested or read: every date
used here passes `check_days`, and every write goes through the M0 gate's permit.

Bars and news come through T-0004's downloader. Quotes do not: a full IEX quote history
for these periods is hundreds of thousands of pages. The plan only ever needs `q_IEX(x)`,
fresh, at known instants x, which is the last valid quote in `[x - 5 s, x]`. So one
request per instant (all symbols) fetches exactly that window, with the same source,
parser and validity rule, and only that quote is kept.

Output under `<data>/calib/` is data-derived and never committed (D-0016).
"""

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from tradebot import store
from tradebot.alpaca_data import MIN_REQUEST_INTERVAL_S, AlpacaData, DownloadError, Session
from tradebot.download import Unit, _rows, download, units
from tradebot.features import FRESH_NS, SnapshotQuote, snapshot_case
from tradebot.gate import Paths, Permit
from tradebot.market import ET, Bar
from tradebot.news import SYMBOLS, Pair
from tradebot.shadow import HISTORY_SESSIONS, earlier_volumes

TRAINING = (date(2025, 10, 1), date(2026, 10, 15))  # plan §1.2
CALIBRATION = (date(2026, 10, 16), date(2026, 11, 13))
CALIBRATION_SESSIONS = 21  # §1.2
LAST_DAY = CALIBRATION[1]
# No request may name an instant at or after this. Separate from, and stricter than, the gate.
REQUEST_CUTOFF = datetime(2026, 11, 14, tzinfo=UTC)
CALENDAR_START = date(2025, 8, 1)  # far enough back for the warm-up sessions
NEWS_START = CALIBRATION[0] - timedelta(days=7)  # an article may be updated after it is made
ARRIVAL_DELAY = timedelta(seconds=120)  # §2.2
LABEL_BARS = 5  # tau + 300 s is the decision time of bar i + 5
SYMBOL_ORDER = tuple(sorted(SYMBOLS))  # C8.2

QUOTE_COLUMNS = {"symbol": "s", "i": "i", "tau": "t", "t_ns": "i", "bid": "d", "ask": "d"}


def check_days(days: Sequence[date]) -> None:
    if any(d > LAST_DAY for d in days):
        raise DownloadError("refusing a date after the last calibration session")


def check_request(params: Mapping) -> None:
    """Refuse any request time at or after the cutoff, and any request without one."""
    for name in ("start", "end"):
        text = params.get(name)
        if not isinstance(text, str):
            raise DownloadError("refusing a request without a start and an end")
        if len(text) == 10:  # a calendar date: midnight UTC
            instant = datetime.fromisoformat(text).replace(tzinfo=UTC)
        else:
            instant = datetime.fromisoformat(text)
        if instant.tzinfo is None or instant >= REQUEST_CUTOFF:
            raise DownloadError("refusing a request time at or after 2026-11-14T00:00:00Z")


def capped_news(params: Mapping) -> dict:
    """The downloader asks for a whole New York day, which on 2026-11-13 runs past the
    cutoff. End that one request just before it: no article that could arrive during the
    session (by 16:00 ET) is lost."""
    last = REQUEST_CUTOFF - timedelta(seconds=1)
    if datetime.fromisoformat(params["end"]) > last:
        return dict(params) | {"end": last.isoformat()}
    return dict(params)


class PreWindowData(AlpacaData):
    """AlpacaData that cannot ask for anything at or after the cutoff. Every historical
    request, the calendar's included, goes through `_get`."""

    def _get(self, client, path: str, params: dict) -> dict:
        if path == "/news":
            params = capped_news(params)
        check_request(params)
        return super()._get(client, path, params)


@dataclass(frozen=True)
class Calendar:
    warmup: tuple[Session, ...]
    training: tuple[Session, ...]
    calibration: tuple[Session, ...]

    @property
    def all(self) -> list[Session]:
        return [*self.warmup, *self.training, *self.calibration]


def split_calendar(sessions: Sequence[Session]) -> Calendar:
    check_days([s.day for s in sessions])
    ordered = sorted(sessions, key=lambda s: s.day)
    before = [s for s in ordered if s.day < TRAINING[0] and s.full][-HISTORY_SESSIONS:]
    training = [s for s in ordered if TRAINING[0] <= s.day <= TRAINING[1]]
    calibration = [s for s in ordered if CALIBRATION[0] <= s.day <= CALIBRATION[1]]
    if len(before) < HISTORY_SESSIONS or not training:
        raise DownloadError("the calendar does not cover the warm-up and training periods")
    if len(calibration) != CALIBRATION_SESSIONS or not all(s.full for s in calibration):
        raise DownloadError("the calibration period is not 21 full sessions")
    return Calendar(tuple(before), tuple(training), tuple(calibration))


def calibration_bars(session: Session) -> list[int]:
    return [i for i in session.eligible_bars() if i % 3 == 0]  # §6.1


def quote_bars(session: Session, training: bool) -> list[int]:
    """The bar indexes whose decision times need `q_IEX`. Calibration gets no label times:
    it uses no outcome."""
    if not training:
        return calibration_bars(session)
    eligible = session.eligible_bars()
    return sorted(set(eligible) | {i + LABEL_BARS for i in eligible})


# --- bars and news -------------------------------------------------------------------


def wanted_units(calendar: Calendar) -> list[Unit]:
    days = [s.day for s in calendar.all]
    count = (LAST_DAY - NEWS_START).days + 1
    news_days = [NEWS_START + timedelta(days=n) for n in range(count)]  # weekends too
    check_days(days + news_days)
    return units(["bars"], ["iex"], SYMBOL_ORDER, days) + units(
        ["news"], [""], SYMBOL_ORDER, news_days
    )


# --- quotes at instants --------------------------------------------------------------


def _quote_path(paths: Paths, day: date):
    return paths.base / "calib" / "quotes" / f"date={day.isoformat()}.parquet"


def _sidecar(paths: Paths, day: date):
    return _quote_path(paths, day).with_suffix(".json")


def quotes_done(paths: Paths, day: date) -> bool:
    return _sidecar(paths, day).is_file() and _quote_path(paths, day).is_file()


def _stamp(instant: datetime) -> str:
    return instant.astimezone(ET).isoformat()


def window_quotes(source, tau: datetime, symbols: Sequence[str]) -> dict[str, tuple]:
    """symbol -> (t_ns, bid, ask): the last VALID IEX quote with `tau - 5 s <= t <= tau`,
    in API order within a timestamp. A symbol without one has no fresh quote."""
    check_days([tau.astimezone(ET).date()])
    start = tau - timedelta(microseconds=FRESH_NS // 1000)
    low, high = store.to_ns(start), store.to_ns(tau)
    params = {
        "symbols": ",".join(symbols),
        "start": _stamp(start),
        "end": _stamp(tau),
        "feed": "iex",
        "limit": 10_000,
        "sort": "asc",
    }
    best: dict[str, tuple] = {}
    seen: set[str] = set()
    while True:
        body = source.quote_page(params)
        if not isinstance(body, dict) or "quotes" not in body:
            raise DownloadError("malformed page")
        by_symbol = body["quotes"] or {}
        if not isinstance(by_symbol, dict) or not set(by_symbol) <= set(symbols):
            raise DownloadError("malformed page")
        for symbol, page in by_symbol.items():
            try:
                rows = _rows(Unit("quotes", "iex", symbol, tau.date()), page or [], 0)
            except (KeyError, TypeError, ValueError, AttributeError):
                raise DownloadError("malformed record") from None
            for row in rows:
                _, ns, bid, ask, *_rest, valid = row
                if not low <= ns <= high:
                    raise DownloadError("a row is outside the requested interval")
                if valid and (symbol not in best or ns >= best[symbol][0]):
                    best[symbol] = (ns, bid, ask)
        token = body.get("next_page_token")
        if not token:
            return best
        if not isinstance(token, str) or token in seen:
            raise DownloadError("bad page token")
        seen.add(token)
        params = params | {"page_token": token}


class Limiter:
    """One request every `interval` seconds across all threads."""

    def __init__(self, interval: float = MIN_REQUEST_INTERVAL_S, sleep=time.sleep,
                 monotonic=time.monotonic):  # fmt: skip
        self._interval, self._sleep, self._monotonic = interval, sleep, monotonic
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._monotonic()
            at = max(now, self._next)
            self._next = at + self._interval
        if at > now:
            self._sleep(at - now)


class QuoteSource:
    """Multi-symbol quote pages through T-0004's AlpacaData (one per thread)."""

    def __init__(self, data, limiter: Limiter):
        self._data, self._limiter = data, limiter

    def quote_page(self, params: dict) -> dict:
        self._limiter.wait()
        return self._data._get(self._data._data, "/stocks/quotes", dict(params))


def download_quote_day(source, permit: Permit, session: Session, training: bool) -> int:
    check_days([session.day])
    permit.require_days([session.day])
    bars = quote_bars(session, training)
    rows = []
    for i in bars:
        tau = session.tau(i)
        found = window_quotes(source, tau, SYMBOL_ORDER)
        tau_ns = store.to_ns(tau)
        rows += [(s, i, tau_ns, t_ns, bid, ask) for s, (t_ns, bid, ask) in found.items()]
    path = _quote_path(permit.paths, session.day)
    store.write_table(permit, path, QUOTE_COLUMNS, [rows])
    store.write_json(
        permit, _sidecar(permit.paths, session.day), {"instants": len(bars), "rows": len(rows)}
    )
    return len(rows)


def download_quotes(
    calendar: Calendar,
    make_source: Callable[[], object],
    permit: Permit,
    workers: int = 4,
    report=print,
) -> dict:
    """Every training and calibration day not yet stored. Resumes by whole days."""
    # Calibration days first: the model calls need only those, so they can run alongside
    # the much longer training download.
    todo = [(s, False) for s in calendar.calibration] + [(s, True) for s in calendar.training]
    check_days([s.day for s, _ in todo])
    permit.require_days([s.day for s, _ in todo])
    counts = {"downloaded": 0, "skipped": 0, "failed": 0}
    pending = [(s, t) for s, t in todo if not quotes_done(permit.paths, s.day)]
    counts["skipped"] = len(todo) - len(pending)
    local = threading.local()

    def one(item):
        session, training = item
        if not hasattr(local, "source"):
            local.source = make_source()
        try:
            rows = download_quote_day(local.source, permit, session, training)
        except DownloadError as error:
            return session, str(error), None
        return session, None, rows

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for session, error, rows in pool.map(one, pending):
            if error:
                counts["failed"] += 1
                report(f"FAILED quotes {session.day}: {error}")
            else:
                counts["downloaded"] += 1
                report(f"ok quotes {session.day}: {rows} rows")
    return counts


def load_quotes(paths: Paths, day: date) -> dict[tuple[str, int], SnapshotQuote]:
    check_days([day])
    if not quotes_done(paths, day):
        raise DownloadError(f"quotes of {day} are not downloaded")
    rows = store.read_columns(_quote_path(paths, day), "symbol, i, t_ns, bid, ask")
    return {
        (symbol, i): SnapshotQuote(t_ns, t_ns, Decimal(bid), Decimal(ask))
        for symbol, i, t_ns, bid, ask in rows
    }


# --- cases ---------------------------------------------------------------------------


def load_bars(paths: Paths, session: Session, symbol: str) -> dict[int, Bar]:
    check_days([session.day])
    unit = Unit("bars", "iex", symbol, session.day)
    if not unit.done(paths):
        raise DownloadError(f"bars of {symbol} {session.day} are not downloaded")
    open_ns = store.to_ns(session.open)
    out: dict[int, Bar] = {}
    columns = "ts_ns, open, high, low, close, volume, vwap"
    for ts_ns, *values in store.read_columns(unit.path(paths), columns):
        i, rest = divmod(ts_ns - open_ns, 60_000_000_000)
        if rest == 0 and 0 <= i < session.bars:
            start = session.open + timedelta(minutes=i)
            out.setdefault(i, Bar(symbol, start, *map(float, values)))
    return out


class History:
    """Earlier full sessions' IEX volumes for `rel_volume_5m`, each file read once."""

    def __init__(self, paths: Paths, calendar: Calendar, symbols: Sequence[str] = SYMBOL_ORDER):
        self._paths, self._symbols = paths, tuple(symbols)
        self._full = [s for s in calendar.all if s.full]
        self._cache: dict[date, dict] = {}

    def before(self, day: date) -> Mapping[str, list]:
        out: dict[str, list] = {s: [] for s in self._symbols}
        for session in [s for s in self._full if s.day < day][-HISTORY_SESSIONS:]:
            if session.day not in self._cache:
                self._cache[session.day] = earlier_volumes(self._paths, [session], self._symbols)
            for symbol in self._symbols:
                out[symbol] += self._cache[session.day][symbol]
        return out


@dataclass(frozen=True)
class Case:
    session: date
    i: int
    symbol: str
    tau: datetime
    features: dict
    quote: SnapshotQuote


def session_cases(
    session: Session,
    bars_of: Mapping[str, Mapping[int, Bar]],
    quotes: Mapping[tuple[str, int], SnapshotQuote],
    earlier: Mapping[str, Sequence],
    wanted: Sequence[int],
    symbols: Sequence[str] = SYMBOL_ORDER,
) -> list[Case]:
    """The decidable cases (§1.7 (a), history), in (tau, symbol) order."""
    out = []
    for i in wanted:
        tau = session.tau(i)
        tau_ns = store.to_ns(tau)
        for symbol in symbols:
            quote = quotes.get((symbol, i))
            features, _ = snapshot_case(bars_of[symbol], quote, i, tau_ns, earlier.get(symbol, ()))
            if features is not None:
                out.append(Case(session.day, i, symbol, tau, features, quote))
    return out


def build_cases(
    paths: Paths,
    session: Session,
    history: History,
    wanted: Sequence[int],
    symbols: Sequence[str] = SYMBOL_ORDER,
) -> tuple[list[Case], dict]:
    quotes = load_quotes(paths, session.day)
    bars = {s: load_bars(paths, session, s) for s in symbols}
    earlier = history.before(session.day)
    return session_cases(session, bars, quotes, earlier, wanted, symbols), quotes


# --- headline pairs ------------------------------------------------------------------


def _instant(ns: int) -> datetime:
    return datetime.fromtimestamp(ns // 1_000_000_000, ET) + timedelta(
        microseconds=(ns % 1_000_000_000) // 1000
    )


def headline_pairs(rows: Sequence[tuple], calibration: Sequence[Session]) -> list[Pair]:
    """`rows` is (news_id, symbol, updated_at_ns, headline). One version per (article,
    symbol); judged only if arrival = updated_at + 120 s falls within 08:55 to the close
    of a calibration session. Queue order: (arrival, article id, symbol)."""
    first: dict[tuple, tuple] = {}
    for news_id, symbol, updated_ns, headline in sorted(rows, key=lambda r: (r[2], r[0], r[1])):
        if symbol in SYMBOLS:
            first.setdefault((news_id, symbol), (updated_ns, headline))
    out = []
    for (news_id, symbol), (updated_ns, headline) in first.items():
        arrival = _instant(updated_ns) + ARRIVAL_DELAY
        if any(s.news_connect <= arrival <= s.close for s in calibration):
            out.append(Pair(news_id, symbol, headline, arrival))
    return sorted(out, key=Pair.order)


def load_news_rows(paths: Paths, wanted: Sequence[Unit]) -> list[tuple]:
    out = []
    for unit in wanted:
        if unit.kind != "news":
            continue
        check_days([unit.day])
        if not unit.done(paths):
            raise DownloadError(f"news of {unit.symbol} {unit.day} is not downloaded")
        columns = "news_id, symbol, epoch_us(updated_at) * 1000, headline"
        out += store.read_columns(unit.path(paths), columns)
    return out


def download_all(
    calendar: Calendar,
    make_data: Callable[[], object],
    permit: Permit,
    workers: int = 4,
    report=print,
) -> dict:
    wanted = wanted_units(calendar)
    data = make_data()
    quiet = lambda line: line.startswith("FAILED") and report(line)  # noqa: E731
    units_counts = download(wanted, data, permit, report=quiet)
    report(f"bars and news units: {units_counts}")
    limiter = Limiter()
    quote_counts = download_quotes(
        calendar, lambda: QuoteSource(make_data(), limiter), permit, workers, report
    )
    report(f"quote days: {quote_counts}")
    return {"bars_news": units_counts, "quote_days": quote_counts}
