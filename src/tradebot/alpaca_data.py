"""Alpaca REST access through alpaca-py (D-0007): market data, news and the PAPER calendar.

Nothing here can place an order: the only trading-API request is `GET /v2/calendar`, on a
client whose base URL is fixed to the paper endpoint (D-0006).

Keys come from the environment (`scripts/with-keys`) and are never logged.
"""

import json
import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from alpaca.common.enums import BaseURL
from alpaca.common.rest import RESTClient

from tradebot.market import ET

PAPER_URL = "https://paper-api.alpaca.markets"
MIN_REQUEST_INTERVAL_S = 0.35  # the free plan allows 200 historical calls a minute


class DownloadError(Exception):
    """A page that was not a well-formed HTTP 200. The message holds no response text."""


def credentials() -> tuple[str, str]:
    key, secret = os.environ.get("APCA_API_KEY_ID"), os.environ.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise DownloadError("Alpaca keys are not set; run through scripts/with-keys")
    if os.environ.get("APCA_API_BASE_URL", PAPER_URL) != PAPER_URL or not key.startswith("PK"):
        raise DownloadError("refusing anything but a paper key and the paper endpoint (D-0006)")
    return key, secret


@dataclass(frozen=True)
class Session:
    """One regular session from Alpaca's calendar."""

    day: date
    open: datetime
    close: datetime

    @property
    def bars(self) -> int:
        return (self.close - self.open) // timedelta(minutes=1)

    @property
    def full(self) -> bool:
        return self.bars == 390

    @property
    def last_eligible(self) -> int:  # plan §1.4: 378 full, 198 half
        return self.bars - 12

    @property
    def flat(self) -> datetime:
        return self.close - timedelta(minutes=5)

    @property
    def news_connect(self) -> datetime:
        return datetime(self.day.year, self.day.month, self.day.day, 8, 55, tzinfo=ET)

    def eligible_bars(self) -> range:
        return range(30, self.last_eligible + 1)

    def tau(self, i: int) -> datetime:
        return self.open + timedelta(minutes=i + 1)

    def kappa(self, i: int) -> datetime:
        return self.tau(i) + timedelta(milliseconds=500)

    def sigma(self, i: int) -> datetime:
        return self.tau(i) + timedelta(milliseconds=1500)


def parse_calendar(rows: list) -> list[Session]:
    def at(day: date, hhmm: str) -> datetime:
        hour, minute = hhmm.split(":")[:2]
        return datetime(day.year, day.month, day.day, int(hour), int(minute), tzinfo=ET)

    sessions = []
    for row in rows:
        day = date.fromisoformat(row["date"])
        sessions.append(Session(day, at(day, row["open"]), at(day, row["close"])))
    return sorted(sessions, key=lambda s: s.day)


def next_scheduled_kappa(calendar: list[Session], after: datetime) -> datetime | None:
    """The first scheduled eligible snapshot time strictly after `after` (plan v1.1 C3):
    a matter of the calendar alone, whether or not any record gets written then."""
    for session in sorted(calendar, key=lambda s: s.day):
        for i in session.eligible_bars():
            if session.kappa(i) > after:
                return session.kappa(i)
    return None


# A parser resource limit, NOT a rule about records: Python itself refuses an integer
# literal of more than this many digits, and `int("1e999999999")` would exhaust memory.
# A number that large, however it is written, makes the whole document unreadable (a
# failed page or a bad frame, reported), and never silently drops one quote.
MAX_NUMBER_DIGITS = 4300


def _bounded_float(text: str) -> Decimal:
    value = Decimal(text)
    if value and value.adjusted() >= MAX_NUMBER_DIGITS:
        raise ValueError("a number is too large to read")
    return value


def _bounded_int(text: str) -> int:
    if len(text.lstrip("-")) > MAX_NUMBER_DIGITS:
        raise ValueError("a number is too large to read")
    return int(text)


def parse_json(text: str | bytes):
    """Non-integer numbers become exact Decimals straight from the text, integers stay
    `int` (plan v1.1 C5). The one parser for historical pages and live frames."""
    return json.loads(text, parse_float=_bounded_float, parse_int=_bounded_int)


def decimal_field(value) -> Decimal:
    """A price from `parse_json`. A float means exactness is already lost."""
    if isinstance(value, Decimal) and value.is_finite():
        return value
    if type(value) is int:
        return Decimal(value)
    raise ValueError("not an exact finite decimal")


def size_field(value) -> int | None:
    """A quote size or bar volume, by VALUE: a finite integer >= 0 (`125`, `125.0`,
    `1.25e2`) becomes a Python int, however large (C5: no digit limit). Anything else
    returns None, which invalidates that record only (plan §0). THE ONE PLACE for this
    rule."""
    if type(value) is int:
        return value if value >= 0 else None
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        return None
    return int(value) if value == value.to_integral_value() else None


def _exact_json(response, **_) -> None:
    """A requests response hook: alpaca-py calls `response.json()`; make it exact."""
    response.json = lambda **__: parse_json(response.content)


class AlpacaData:
    """Raw pages from the historical market-data and news APIs, and the paper calendar."""

    def __init__(self, sleep=time.sleep, monotonic=time.monotonic):
        key, secret = credentials()
        self._data = RESTClient(BaseURL.DATA, key, secret, api_version="v2", raw_data=True)
        self._news = RESTClient(BaseURL.DATA, key, secret, api_version="v1beta1", raw_data=True)
        self._paper = RESTClient(
            BaseURL.TRADING_PAPER, key, secret, api_version="v2", raw_data=True
        )
        for client in (self._data, self._news):  # alpaca-py is pinned for this
            client._session.hooks["response"].append(_exact_json)
        self._sleep, self._monotonic, self._last = sleep, monotonic, 0.0

    def __repr__(self) -> str:
        return "AlpacaData()"

    def _get(self, client: RESTClient, path: str, params: dict) -> dict:
        wait = self._last + MIN_REQUEST_INTERVAL_S - self._monotonic()
        if wait > 0:
            self._sleep(wait)
        self._last = self._monotonic()
        try:
            return client.get(path, dict(params))
        except Exception as error:  # alpaca-py puts the response text in the message
            status = getattr(error, "status_code", None)
            raise DownloadError(f"request failed ({status or type(error).__name__})") from None

    def pages(self, kind: str, params: dict) -> Iterator[list]:
        """Every page of `bars`, `quotes` (one symbol) or `news`, or DownloadError."""
        client = self._news if kind == "news" else self._data
        path = "/news" if kind == "news" else f"/stocks/{kind}"
        params = dict(params)
        seen: set[str] = set()
        while True:
            body = self._get(client, path, params)
            if not isinstance(body, dict) or kind not in body:
                raise DownloadError("malformed page")
            rows = body[kind]
            if kind != "news" and isinstance(rows, dict):
                rows = rows.get(params["symbols"], [])
            if rows is not None and not isinstance(rows, list):
                raise DownloadError("malformed page")
            yield rows or []
            token = body.get("next_page_token")
            if not token:
                return
            if not isinstance(token, str) or token in seen:
                raise DownloadError("bad page token")
            seen.add(token)
            params["page_token"] = token

    def calendar(self, start: date, end: date) -> list[Session]:
        params = {"start": start.isoformat(), "end": end.isoformat()}
        return parse_calendar(self._get(self._paper, "/calendar", params))
