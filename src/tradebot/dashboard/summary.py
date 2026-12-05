"""Counts and statuses from `<data>/shadow/`, built field by field and then checked
later checked against the allow-list. Nothing is written. Prices, features, scores,
probabilities and judgment content are never selected. From M0 only the pinned identities
are kept, so that a served name is shown only if it is exactly the pinned one.
"""

import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path

from tradebot import strictjson
from tradebot.dashboard import allow, snapshot
from tradebot.decision import PINNED_MODELS
from tradebot.gate import load_m0
from tradebot.market import ET
from tradebot.news import SYMBOLS
from tradebot.schedule import MIN_SAMPLE_DAYS, MIN_TRADES

REFRESH_S = 60  # the log is copied at most this often, and only while someone is looking
STALLED_AFTER = timedelta(minutes=10)
JOB_START = clock_time(8, 25)  # scripts/shadow-schedule, Eastern
MAX_HISTORY = 130
# NYSE full-day and 13:00 closures from the first session of the study on. The dashboard
# holds no Alpaca key, so it cannot ask the calendar. Used for display only.
HOLIDAYS = frozenset(
    date.fromisoformat(d)
    for d in (
        "2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26",
        "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
    )
)  # fmt: skip
HALF_DAYS = frozenset(date.fromisoformat(d) for d in ("2026-11-27", "2026-12-24", "2027-11-26"))

_LATE = {"after_sigma", "sent_late", "received_by_kappa", "sent_before_kappa"}
_INVALID = {"invalid_answer", "unparsable_body", "missing_model_or_provider"}
_NOT_SENT = {"unsent", "not_dispatched", "no_snapshot"}


def outcome_of(reason: str | None) -> str:
    """A call's recorded reason as one of the fixed words of `allow.OUTCOMES`. The recorder
    does not tell a refusal inside `answers` from another invalid answer."""
    if reason is None:
        return "used"
    if reason in ("timeout", "identity_mismatch", "connection_error"):
        return reason
    if reason in ("refusal", "error_in_body"):
        return "refusal"
    if reason in _INVALID:
        return "invalid_answer"
    if reason in _LATE:
        return "late"
    if reason in _NOT_SENT or reason.startswith("unsent"):
        return "not_sent"
    if reason.startswith("http_"):
        return "http_error"
    if reason.startswith("model_"):
        return "model_frozen"
    return "other"


def _zulu(instant: datetime) -> str:
    return instant.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def pinned_identities(data_root: Path) -> dict[str, tuple[str, str]]:
    """M0's identity per model. No readable M0 means every served identity is unknown."""
    try:
        models = load_m0(data_root).models
    except Exception:
        return {}
    return {m: pin.identity for m, pin in models.items() if pin.identity}


def _read_json(path: Path, shape=dict) -> dict | None:
    """None, shown as unavailable, for a file that is missing or fails the strict reader."""
    try:
        return strictjson.loads(path.read_bytes(), shape)
    except (OSError, strictjson.IntegrityError):
        return None


def read_coverage(shadow: Path) -> dict[date, dict]:
    out = {}
    for path in sorted((shadow / "coverage").glob("*.json")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if (record := _read_json(path, strictjson.COVERAGE)) is not None:
            out[day] = record
    return out


# A latency or a cost outside what one call can be is left out of every figure, and counted.
_LATENCY = f"CASE WHEN latency_ms BETWEEN 0 AND {allow.MAX_LATENCY_MS} THEN latency_ms END"
_COST = r"""try_cast(regexp_extract(usage, '"cost": ([^,}]+)', 1) AS DOUBLE)"""
_SPEND = f"coalesce(sum({_COST}) FILTER ({_COST} BETWEEN 0 AND {allow.MAX_CALL_USD}), 0)"
_REJECTED = f"""SELECT count(*) FILTER (latency_ms IS NOT NULL AND ({_LATENCY}) IS NULL)
 + count(*) FILTER (regexp_matches(usage, '"cost":')
                    AND NOT coalesce({_COST} BETWEEN 0 AND {allow.MAX_CALL_USD}, false))
 FROM calls"""


def _calls_query(db, where: str, parameters: list) -> dict:
    """Per (model, kind): outcome counts, latency percentiles and spend."""
    out: dict = {}
    for model, kind, reason, count in db.execute(
        f"SELECT model, kind, reason, count(*) FROM calls {where} GROUP BY ALL", parameters
    ).fetchall():
        entry = out.setdefault((model, kind), _no_calls())
        entry["calls"]["total"] += count
        entry["calls"][outcome_of(reason)] += count
    for model, kind, p50, p95, high, spend in db.execute(
        f"SELECT model, kind, quantile_cont({_LATENCY}, 0.5), quantile_cont({_LATENCY}, 0.95), "
        f"max({_LATENCY}), {_SPEND} FROM calls {where} GROUP BY ALL",
        parameters,
    ).fetchall():
        entry = out.setdefault((model, kind), _no_calls())
        entry["latency"] = {
            name: None if value is None else round(float(value), 1)
            for name, value in (("p50_ms", p50), ("p95_ms", p95), ("max_ms", high))
        }
        entry["spend"] = float(spend)
    return out


def _no_calls() -> dict:
    return {
        "calls": {"total": 0} | {name: 0 for name in allow.OUTCOMES},
        "latency": {"p50_ms": None, "p95_ms": None, "max_ms": None},
        "spend": 0.0,
    }


def _models(db, session: str | None, statuses: dict, identities: dict) -> list[dict]:
    """Every pinned model, for one session or (None) for all of them."""
    where, parameters = ("WHERE session = ?", [session]) if session else ("", [])
    calls = _calls_query(db, where, parameters) if db else {}
    served: dict = {}
    decisions: dict = {}
    judgments: dict = {}
    if db:
        also = "AND" if where else "WHERE"
        for model, name, provider, count in db.execute(
            f"SELECT model, served_model, provider, count(*) FROM calls {where} {also} "
            "served_model IS NOT NULL GROUP BY ALL ORDER BY ALL",
            parameters,
        ).fetchall():
            pinned = identities.get(model)
            # Anything but the exact pinned pair is shown as a marker, never as its text.
            key = pinned
            if pinned is None:
                key = ("unknown", "unknown")
            elif (name, provider) != pinned:
                key = ("mismatch", "mismatch")
            rows = served.setdefault(model, {})
            rows[key] = rows.get(key, 0) + count
        for model, answered, count in db.execute(
            f"SELECT model, reason = 'score', count(*) FROM decisions {where} GROUP BY ALL",
            parameters,
        ).fetchall():
            entry = decisions.setdefault(model, {"answered": 0, "unanswered": 0})
            entry["answered" if answered else "unanswered"] += count
        judgments = dict(
            db.execute(
                f"SELECT model, count(*) FROM judgments {where} GROUP BY ALL", parameters
            ).fetchall()
        )
    out = []
    for model in PINNED_MODELS:
        price = calls.get((model, "price"), _no_calls())
        news = calls.get((model, "news"), _no_calls())
        status = statuses.get(model, "unknown")
        out.append(
            {
                "model": model,
                "status": status if allow.MODEL_STATUS.check(status) else "unknown",
                "price_calls": price["calls"],
                "news_calls": news["calls"],
                "price_latency": price["latency"],
                "news_latency": news["latency"],
                "served": [
                    {"served_model": name, "provider": provider, "calls": count}
                    for (name, provider), count in served.get(model, {}).items()
                ],
                "decisions": decisions.get(model, {"answered": 0, "unanswered": 0}),
                "judgments": judgments.get(model, 0),
                "spend_usd": price["spend"] + news["spend"],
            }
        )
    return out


def _by_session(db) -> dict[date, dict]:
    days: dict[date, dict] = {}
    if not db:
        return days

    def entry(session: str) -> dict:
        try:
            day = date.fromisoformat(session)
        except (TypeError, ValueError):
            day = None  # not a date: collected here and discarded below
        return days.setdefault(
            day,
            {"runs": 0, "records": 0, "decidable": 0, "support": 0, "calls": 0,
             "judgments": 0, "spend": 0.0},
        )  # fmt: skip

    for session, count in db.execute("SELECT session, count(*) FROM runs GROUP BY ALL").fetchall():
        entry(session)["runs"] = count
    for session, records, decidable, support in db.execute(
        "SELECT session, count(*), count(*) FILTER (WHERE d), count(*) FILTER (WHERE s) FROM "
        "(SELECT session, symbol, i, bool_or(decidable) AS d, bool_or(support) AS s "
        "FROM snapshots GROUP BY ALL) GROUP BY ALL"
    ).fetchall():
        entry(session).update(records=records, decidable=decidable, support=support)
    for session, count, spend in db.execute(
        f"SELECT session, count(*), {_SPEND} FROM calls GROUP BY ALL"
    ).fetchall():
        entry(session).update(calls=count, spend=float(spend))
    for session, count in db.execute(
        "SELECT session, count(*) FROM judgments GROUP BY ALL"
    ).fetchall():
        entry(session)["judgments"] = count
    days.pop(None, None)
    return days


def _events(db, session: str) -> list[dict]:
    counts: dict[str, int] = {}
    if db:
        for name, count in db.execute(
            "SELECT event, count(*) FROM events WHERE session = ? GROUP BY ALL", [session]
        ).fetchall():
            if name in ("clock_offset_ms", "wall_minus_bot_clock_ms"):
                continue
            name = name if name in allow.EVENTS else "other"
            counts[name] = counts.get(name, 0) + count
    return [{"event": name, "count": counts[name]} for name in sorted(counts)]


def _dropped(db) -> dict[str, int]:
    """Dropped news pairs per model, all sessions; the detail starts with the model ID."""
    if not db:
        return {}
    rows = db.execute(
        "SELECT split_part(detail, ' ', 1), count(*) FROM events "
        "WHERE event = 'news_pair_dropped' GROUP BY ALL"
    ).fetchall()
    return dict(rows)


def day_status(day: date, now: datetime, runs: int, record: dict | None,
               last_activity: datetime | None) -> str:  # fmt: skip
    if record is not None:
        if record.get("unsealable") is True:
            return "unsealable"
        if record.get("sample_day") is True:
            return "sample"
        return "excluded" if record.get("resolved") is True else "pending"
    eastern = now.astimezone(ET)
    if day == eastern.date():
        close = clock_time(13 if day in HALF_DAYS else 16)
        if eastern.time() >= close:
            return "closed" if runs else "missed"
        if not runs:
            # A run row is written only after the warm-up downloads; by the open, missing.
            return "waiting" if eastern.time() < clock_time(9, 30) else "missed"
        # Nothing is recorded before the streams connect at 08:55.
        quiet = last_activity is None or now - last_activity > STALLED_AFTER
        return "stalled" if quiet and eastern.time() >= clock_time(9, 40) else "running"
    return "recorded" if runs else "missed"


def _is_session(day: date) -> bool:
    return day.weekday() < 5 and day not in HOLIDAYS


def _qualifying(shadow: Path) -> tuple[bool | None, list[dict]]:
    """Qualifying-trade COUNTS from the evaluator's `readiness.json`, and whether they are
    official readiness. Nothing else of the file is taken."""
    shape = strictjson.Open(official=bool, strategies=strictjson.ListOf(dict))
    record = _read_json(shadow / "readiness.json", shape) or {}
    entries = record.get("strategies")
    names = ("model", "variant", "trades", "sample_days")
    rows = [
        {name: entry.get(name) for name in names}
        for entry in (entries if isinstance(entries, list) else ())
        if isinstance(entry, dict)
    ]
    return record.get("official"), rows


def _day_row(day: date, status: str, counts: dict | None, record: dict | None) -> dict:
    counts = counts or {}
    coverage = outage = eligible = None
    if record is not None:
        symbols = record.get("execution_coverage")
        symbols = symbols if isinstance(symbols, dict) else {}
        coverage = {
            name: record.get(name) is True
            for name in (
                "download_complete", "seal_ok", "execution_ok", "support_ok", "sample_day",
            )
        }  # fmt: skip
        coverage["symbols"] = len(symbols) or len(SYMBOLS)
        coverage["symbols_passing"] = sum(
            isinstance(s, dict) and s.get("passes") is True for s in symbols.values()
        )
        cases = record.get("cases") if isinstance(record.get("cases"), dict) else {}
        eligible = record.get("eligible_cases")
        outage = cases.get("outage")
    cases = {name: counts.get(name, 0) for name in ("records", "decidable", "support")}
    if record is not None and isinstance(record.get("cases"), dict):
        # The sealed view: support there excludes outages.
        cases = {name: record["cases"].get(name) for name in cases}
    return {
        "date": day.isoformat(),
        "status": status,
        "runs": counts.get("runs", 0),
        "cases": cases | {"outage": outage},
        "eligible_cases": eligible,
        "calls": counts.get("calls", 0),
        "judgments": counts.get("judgments", 0),
        "spend_usd": counts.get("spend", 0.0),
        "coverage": coverage,
    }


def last_activity(shadow: Path, day: date) -> datetime | None:
    """The newest change the recorder made today: its log, or a recorded stream part."""
    newest = 0.0
    log = shadow / "decisions.duckdb"
    paths = [log, snapshot.wal(log)]
    recorded = shadow / "recorded" / f"date={day.isoformat()}"
    paths += [recorded / kind for kind in ("bars", "quotes", "news")]  # new parts touch these
    for path in paths:
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            pass
    return datetime.fromtimestamp(newest, UTC) if newest else None


def build(shadow: Path, db, now: datetime, data_as_of: datetime | None, data_ok: bool) -> dict:
    """`db` is a connection to a COPY of the log, or None."""
    today = now.astimezone(ET).date()
    coverage = read_coverage(shadow)
    sessions = _by_session(db)
    status_file = _read_json(shadow / "model_status.json") or {}
    entries = status_file.get("models")
    statuses = {
        model: entry.get("status")
        for model, entry in (entries.items() if isinstance(entries, dict) else ())
        if isinstance(entry, dict)
    }
    activity = last_activity(shadow, today)
    identities = pinned_identities(shadow.parent)
    recorded = [d for d in (*sessions, *coverage) if d <= today]
    history = []
    day = today
    while recorded and day >= min(recorded) and len(history) < MAX_HISTORY:
        counts, record = sessions.get(day), coverage.get(day)
        if counts or record or _is_session(day):
            runs = (counts or {}).get("runs", 0)
            status = day_status(day, now, runs, record, activity)
        elif day.weekday() < 5:
            status = "holiday"
        else:
            day -= timedelta(days=1)
            continue
        history.append(_day_row(day, status, counts, record))
        day -= timedelta(days=1)

    counts, record = sessions.get(today), coverage.get(today)
    runs = (counts or {}).get("runs", 0)
    if _is_session(today) or counts or record:
        today_status = day_status(today, now, runs, record, activity)
        if today_status == "missed" and not recorded:
            today_status = "waiting"
    else:
        today_status = "holiday"
    session = today.isoformat()
    models_today = _models(db, session, statuses, identities)
    models_all = _models(db, None, statuses, identities)
    rejected = db.execute(_REJECTED).fetchone()[0] if db else 0
    dropped = _dropped(db)
    totals = {m["model"]: m["judgments"] for m in models_all}
    official, qualifying = _qualifying(shadow)
    out = {
        "generated_at": _zulu(now),
        "data_as_of": data_as_of and _zulu(data_as_of),
        "data_ok": data_ok,
        "today": {
            "date": session,
            "status": today_status,
            "last_activity_at": activity and _zulu(activity),
            "day": _day_row(today, today_status, counts, record) if counts or record else None,
            "events": _events(db, session),
        },
        "models": models_today,
        "models_all": models_all,
        "news": [
            {
                "model": m["model"],
                "today": m["judgments"],
                "total": totals[m["model"]],
                "dropped_pairs": dropped.get(m["model"], 0),
            }
            for m in models_today
        ],
        "coverage": {
            "sample_days": sum(r.get("sample_day") is True for r in coverage.values()),
            "sample_days_target": MIN_SAMPLE_DAYS,
            "trades_target": MIN_TRADES,
            "official": official,
            "strategies": qualifying,
        },
        "spend": {
            "total_usd": sum(s["spend"] for s in sessions.values()),
            "today_usd": (counts or {}).get("spend", 0.0),
        },
        "history": history,
        "dropped": rejected,
    }
    return out


class Summaries:
    """The current summary, computed on demand, cached, one computation at a time.

    The log is copied again only when it has changed and at least `refresh_s` has passed.
    If a copy cannot be read, the last good one is served with `data_ok: false`."""

    def __init__(
        self,
        shadow: Path,
        refresh_s: float = REFRESH_S,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        report: Callable[[str], None] = lambda line: None,
    ):
        self.shadow, self._refresh_s = Path(shadow), refresh_s
        self._now, self._monotonic, self._report = now, monotonic, report
        self._lock = threading.Lock()
        self._value: dict | None = None
        self._at = 0.0
        self._stamp: tuple | None = None

    def identities(self) -> dict[str, tuple[str, str]]:
        return pinned_identities(self.shadow.parent)

    def get(self) -> dict:
        """Unchecked: whatever sends it passes it through `allow.sanitize` first."""
        with self._lock:
            now = self._now()
            if self._value is not None:
                if self._monotonic() - self._at < self._refresh_s:
                    return self._value
            self._value = self._compute(now)
            self._at = self._monotonic()
            return self._value

    def _compute(self, now: datetime) -> dict:
        log = self.shadow / "decisions.duckdb"
        stamp = snapshot.stamp(log)
        if stamp[0] is None:
            return build(self.shadow, None, now, None, True)
        # An unchanged log still needs a rebuild: statuses depend on the time and on the
        # coverage files, and the copy is cheap.
        try:
            with snapshot.opened(log) as db:
                value = build(self.shadow, db, now, now, True)
        except Exception as error:  # a torn copy, or a schema that is not there yet
            self._report(f"snapshot failed: {type(error).__name__}")
            if self._value is not None:
                return self._value | {"generated_at": _zulu(now), "data_ok": False}
            return build(self.shadow, None, now, None, False)
        return value
