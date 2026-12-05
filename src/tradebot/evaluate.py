"""Replay every sealed shadow session through the §4.1 simulator (`scripts/evaluate-sessions`).

Two outputs, from the same simulation:

- **counts** (printed, and `<data>/shadow/readiness.json`): qualifying trades per decision
  strategy, sample-day status and progress toward 20 days and 300 trades. They are official
  readiness evaluations (§7.6) only once M2 exists; before that they are labelled
  "provisional counts, not readiness";
- **the founder's provisional page** (D-0031), written to one owner-only file outside the
  repository and nowhere else. NO AGENT MAY READ IT. It is never an input to anything:
  `counts` is computed and written before it, and takes nothing from it.

P&L exists inside the simulator only (§6.2). Nothing here prints or logs a price, a P&L,
a score or a threshold; a failure prints the error's type alone.

The statistics and the final run (§7) are a later task. NO ORDERS are ever placed.
"""

import argparse
import hashlib
import json
import os
import sys
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

from tradebot import b4, provisional, sealed, store, strictjson
from tradebot import schedule as sch
from tradebot.afterclose import seal_path
from tradebot.alpaca_data import AlpacaData
from tradebot.costs import ZERO, Costs, exact
from tradebot.dashboard import snapshot
from tradebot.decision import PINNED_MODELS
from tradebot.gate import (
    M0,
    WINDOW_START,
    GateError,
    Paths,
    Permit,
    authorize,
    manifest_hash,
)
from tradebot.market import ET
from tradebot.news import SYMBOLS
from tradebot.sessions import Session
from tradebot.simulator import ACTIVE, CLOSED, MISMATCH, NOT_TESTED, Copy, Result, Simulator
from tradebot.strategies import (
    NO_NEWS,
    WITH_NEWS,
    Completed,
    ModelStrategy,
    Momentum,
    Scored,
    Threshold,
    b1_daily,
    b1_hold,
    b2_candidates,
    run_b2,
)
from tradebot.support import Tick

B4_NAME = "B4-no-news"
B4_NEWS = "pending M1"
PRE_M2 = "provisional counts, not readiness"
OFFICIAL = "official readiness counts"
NICE = 10


# --- the frozen inputs: M0, M2, the B4 fit ---------------------------------------------


def load_m2(root: Path, m0: M0) -> Decimal | None:
    """The CAT per-share rate of M2 (§6.2), or None if there is no M2. An M2 that exists
    and is not exactly right is an error. The plan fixes M2's content, not its file format;
    this reads M0's format: {"manifest": "M2", "sha256": ..., "body": {"m0_sha256": ...,
    "cat_per_share": "<decimal text>"}}."""
    path = Path(root) / "manifest" / "M2.json"
    if not os.path.lexists(path):
        return None
    refused = GateError("M2 exists but is not valid")
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise refused
        document = strictjson.loads(path.read_bytes())
        # Explicit checks, never `assert`: `python -O` must not skip them.
        if not isinstance(document, dict) or set(document) != {"manifest", "sha256", "body"}:
            raise refused
        body = document["body"]
        if not isinstance(body, dict) or set(body) != {"m0_sha256", "cat_per_share"}:
            raise refused
        if document["manifest"] != "M2" or body["m0_sha256"] != m0.sha256:
            raise refused
        if document["sha256"] != manifest_hash(body):
            raise refused
        if not isinstance(body["cat_per_share"], str):
            raise refused
        rate = Decimal(body["cat_per_share"])
        if not (rate.is_finite() and rate >= 0):
            raise refused
    except Exception:
        raise refused from None
    return rate


def threshold_of(record: Mapping) -> Threshold | None:
    if "not_tested" in record:
        return None
    return Threshold(float(record["theta"]), strict=record["comparator"] == ">")


def load_b4(root: Path, m0: M0) -> tuple[b4.Fit | None, Threshold | None]:
    """The frozen B4-no-news fit, hash-checked against M0, and its threshold."""
    entry = m0.body["b4_no_news"]
    if "not_computable" in entry:
        return None, None
    try:
        document = strictjson.loads((Path(root) / "manifest" / "b4_no_news.json").read_bytes())
        fitted = b4.frozen(document, entry["coefficients_sha256"])
    except Exception:
        raise GateError("the B4 fit is missing or does not match M0") from None
    return fitted, threshold_of(entry["threshold"])


def calendar_sessions(calendar) -> list[Session]:
    """Alpaca's calendar from the first window session: session number n is entry n - 1."""
    out = []
    for row in sorted(calendar, key=lambda s: s.day):
        if row.day < WINDOW_START:
            continue
        times = (row.open.astimezone(ET).time(), row.close.astimezone(ET).time())
        if times not in ((time(9, 30), time(16)), (time(9, 30), time(13))):
            raise GateError(f"unexpected session hours on {row.day}")
        out.append(Session(row.day, half=times[1] == time(13)))
    return out


# --- exclusions are for good (§1.7: "excluded from then on") -----------------------------
#
# Each exclusion decided before S* is written ONCE, as its own file in a numbered hash chain
# beside the selection: `store.write_once` is atomic and never replaces. A record that is
# altered or missing from the chain refuses the run. The count written with the counts
# (`readiness.json`, and the selection) shows a chain cut short at its end.

EXCLUDED = (sealed.NOT_SAMPLE, sealed.UNSEALABLE, sealed.MISMATCHED)
_EXCLUSION_KEYS = {"n", "previous", "m0_sha256", "date", "reason", "seal_sha256"}


def exclusion_path(paths: Paths, n: int) -> Path:
    return paths.shadow / f"readiness-exclusion-{n:04d}.json"


def load_exclusions(permit: Permit) -> tuple[dict[date, str], str | None]:
    """(session -> reason, the chain's last hash). Anything but an intact chain is refused."""
    paths = permit.paths
    refused = GateError("the exclusion records are altered or incomplete")
    out: dict[date, str] = {}
    previous = None
    try:
        files = sorted(paths.shadow.glob("readiness-exclusion-*.json"))
        for n, path in enumerate(files, 1):
            if path != exclusion_path(paths, n) or path.is_symlink():
                raise refused
            document = strictjson.loads(path.read_bytes())
            body = document["body"]
            if set(document) != {"sha256", "body"} or set(body) != _EXCLUSION_KEYS:
                raise refused
            if document["sha256"] != manifest_hash(body):
                raise refused
            if body["n"] != n or body["previous"] != previous or body["reason"] not in EXCLUDED:
                raise refused
            if body["m0_sha256"] != permit.require_m0().sha256:
                raise refused
            day = date.fromisoformat(body["date"])
            if day in out:
                raise refused
            out[day], previous = body["reason"], document["sha256"]
        for name in ("readiness.json", SELECTION):  # never fewer than already reported
            path = paths.shadow / name
            if os.path.lexists(path):
                known = strictjson.loads(path.read_bytes())
                known = known["body"]["counts"] if name == SELECTION else known
                if len(out) < known.get("exclusions", 0):
                    raise refused
    except Exception:
        raise refused from None
    return out, previous


def apply_exclusions(
    permit: Permit, statuses: dict[date, sealed.SessionStatus], record: bool
) -> int:
    """Keep every recorded exclusion, whatever the files say now; with `record` (before
    S*), also record those decided now. Returns how many are recorded."""
    known, previous = load_exclusions(permit)
    for day, status in statuses.items():
        if day in known:
            # A log once distrusted is never read again: every case stays an outage.
            trusted = known[day] == sealed.NOT_SAMPLE
            entries = status.entries if trusted else None
            statuses[day] = sealed.SessionStatus(known[day], True, entries)
        elif record and status.status in EXCLUDED:
            seal = seal_path(permit.paths, day)
            body = {
                "n": len(known) + 1,
                "previous": previous,
                "m0_sha256": permit.require_m0().sha256,
                "date": day.isoformat(),
                "reason": status.status,
                "seal_sha256": hashlib.sha256(seal.read_bytes()).hexdigest()
                if seal.is_file()
                else None,
            }
            previous = manifest_hash(body)
            document = {"sha256": previous, "body": body}
            path = exclusion_path(permit.paths, body["n"])
            store.write_once(permit, path, json.dumps(document).encode())
            known[day] = status.status
            statuses[day] = sealed.SessionStatus(status.status, True, status.entries)
    return len(known)


# --- the simulation ----------------------------------------------------------------------


@dataclass
class Evaluation:
    sessions: list[Session]  # the simulated ones: every regular session from shadow start
    numbers: dict[date, int]  # session number from 2026-11-17
    statuses: dict[date, sealed.SessionStatus]
    exclusions: int  # recorded for good
    result: Result = field(repr=False)
    not_tested: dict[str, str]  # model -> reason
    thresholds: dict[tuple[str, str], Threshold | None] = field(repr=False)
    cost: dict = field(repr=False)  # day -> `sealed.Loaded.cost`

    def sample_days(self) -> list[date]:
        return [s.date for s in self.sessions if self.statuses[s.date].status == sealed.SAMPLE]

    def frozen_in(self, model: str) -> int | None:
        """The number of the session containing Φ_m: the first not closed before it."""
        phi = self.result.freezes.get(model)
        if phi is None:
            return None
        return next((self.numbers[s.date] for s in self.sessions if phi <= s.close), None)

    def last_number(self, model: str) -> float:
        """§7.2: a frozen model's sample ends with the session containing Φ_m."""
        frozen = self.frozen_in(model)
        return float("inf") if frozen is None else frozen

    def qualifying(self, model: str, strategy: str, through: int | None = None) -> list:
        """§7.1: CLOSED trades from cases in support on sample days, in the model's copy."""
        end = min(self.last_number(model), float("inf") if through is None else through)
        days = {d for d in self.sample_days() if self.numbers[d] <= end}
        return [
            p
            for p in self.result.positions(model, strategy)
            if p.state == CLOSED and p.case[0] in days
        ]

    def progress(self, through: int) -> dict[str, sch.Progress]:
        """Counts only, for evaluation number `through` (§7.6)."""
        out = {}
        for model in PINNED_MODELS:
            for news in (False, True):
                variant = WITH_NEWS if news else NO_NEWS
                name = f"{model}:{variant}"
                reason = self.not_tested.get(model)
                if reason is None and self.thresholds[model, variant] is None:
                    reason = "no threshold in M0"
                end = min(self.last_number(model), through)
                days = sum(self.numbers[d] <= end for d in self.sample_days())
                trades = len(self.qualifying(model, name, through))
                out[name] = sch.Progress(trades, days, self.frozen_in(model), reason)
        return out


def simulate(
    permit: Permit,
    calendar: Sequence[Session],
    now: int,
    costs: Costs,
    symbols: Sequence[str] = SYMBOLS,
) -> Evaluation | None:
    """Every regular session from the first shadow session to the last one the after-close
    job has recorded, in one run of the simulator. None: there is nothing yet."""
    m0, paths = permit.require_m0(), permit.paths
    numbers = {s.date: n for n, s in enumerate(calendar, 1)}
    if not paths.log.is_file():
        return None
    fitted, _ = load_b4(paths.root, m0)
    with snapshot.opened(paths.log) as db:  # a private copy: the original is never locked
        recorded = sealed.log_days(db) | sealed.coverage_days(paths.shadow)
        covered = sealed.coverage_days(paths.shadow)
        closed = [s for s in calendar if s.close < now]
        shadow = [s.date for s in closed if s.date in recorded]
        last = max((s.date for s in closed if s.date in covered), default=None)
        if not shadow or last is None or last < shadow[0]:
            return None
        sessions = [s for s in calendar if shadow[0] <= s.date <= last]
        statuses = {s.date: sealed.session_status(paths, s.date) for s in sessions}
        # After S* nothing more is excluded: a mismatch is then the final run's (§7.6).
        fixed = os.path.lexists(selection_path(paths))
        exclusions = apply_exclusions(permit, statuses, record=not fixed)
        loaded = {}
        for session in sessions:
            loaded[session.date] = sealed.load_session(db, session, statuses[session.date].entries)

    not_tested = {m: pin.not_tested for m, pin in m0.models.items() if pin.not_tested}
    first_kappa = min((x.first_kappa for x in loaded.values() if x.first_kappa), default=None)
    for one in loaded.values():
        for answer in one.answers:  # §3.4: before the first shadow snapshot
            if answer.kind == MISMATCH and first_kappa and answer.received < first_kappa:
                not_tested.setdefault(answer.model, "identity changed before the window")

    thresholds = {
        (m, v): None if m in not_tested else threshold_of(m0.body["thresholds"][f"{m}|{v}"])
        for m in PINNED_MODELS
        for v in (NO_NEWS, WITH_NEWS)
    }
    cases = [c for one in loaded.values() for c in one.cases]
    scores = {}
    if fitted is not None:
        scored = [c for c in cases if c.decidable]
        features = [loaded[c.session].features[c.key] for c in scored]
        values = fitted.score(features, [c.symbol for c in scored])
        scores = {c.key: float(v) for c, v in zip(scored, values, strict=True)}
    b3 = threshold_of(m0.body["thresholds"]["b3"])
    b4_threshold = load_b4(paths.root, m0)[1]
    copies = [
        Copy(
            m,
            m,
            (
                ModelStrategy(m, False, thresholds[m, NO_NEWS]),
                ModelStrategy(m, True, thresholds[m, WITH_NEWS]),
                Momentum(b3),
                Scored(B4_NAME, b4_threshold, scores),
            ),
        )
        for m in PINNED_MODELS
    ]
    result = Simulator(
        sessions=sessions,
        cases=cases,
        answers=[a for one in loaded.values() for a in one.answers],
        copies=copies,
        costs=costs,
        models={m: NOT_TESTED if m in not_tested else ACTIVE for m in PINNED_MODELS},
        news_entitled=m0.news_entitlement,
        stream=sealed.stream_ticks(paths, m0.exec_feed, [s.date for s in sessions], symbols),
    ).run()
    cost = {day: one.cost for day, one in loaded.items()}
    return Evaluation(sessions, numbers, statuses, exclusions, result, not_tested, thresholds, cost)


# --- counts and readiness ----------------------------------------------------------------


def evaluable(ev: Evaluation, calendar: Sequence[Session], now: int) -> list[sch.SessionState]:
    """One state per session number, up to the first shadow session still unresolved:
    evaluations run strictly in session order (§7.6)."""
    states = []
    first = ev.sessions[0].date
    for session in calendar:
        if session.close >= now:
            break
        if session.date < first:
            states.append(sch.SessionState(shadow=False))
            continue
        status = ev.statuses.get(session.date)
        if status is None or not status.resolved:
            break
        states.append(sch.SessionState(shadow=True))
    return states


def official_readiness(
    ev: Evaluation, calendar: Sequence[Session], now: int, m2: bool
) -> sch.Readiness:
    """§7.6. Refused before M2: the fee schedule is not fixed."""
    if not m2:
        raise GateError("M2 does not exist: no official readiness counts (plan §7.6)")
    states = evaluable(ev, calendar, now)
    return sch.readiness(states, len(states), m2=True, evaluate=ev.progress)


def counts(
    ev: Evaluation, calendar: Sequence[Session], now: int, m2: bool, as_of: datetime
) -> dict:
    """What may be shown before the run (§6.2): counts, statuses and coverage only."""
    trigger, settled, evaluated = None, {}, None
    if m2:
        ready = official_readiness(ev, calendar, now, m2)
        trigger, settled = ready.trigger, dict(ready.statuses)
        evaluated = ready.evaluated[-1] if ready.evaluated else 0
        progress = ready.counts[evaluated] if evaluated else ev.progress(0)
    else:
        progress = ev.progress(max(ev.numbers[s.date] for s in ev.sessions))
    strategies = []
    for name, p in progress.items():
        model, variant = name.rsplit(":", 1)
        status = settled.get(name)
        if status is None and p.not_tested:
            status = f"not tested ({p.not_tested})"
        strategies.append(
            {"model": model, "variant": variant, "trades": p.trades,
             "sample_days": p.sample_days, "status": status or "collecting"}
        )  # fmt: skip
    return {
        "label": OFFICIAL if m2 else PRE_M2,
        "official": m2,
        "exclusions": ev.exclusions,
        "generated_at": as_of.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "trades_target": sch.MIN_TRADES,
        "sample_days_target": sch.MIN_SAMPLE_DAYS,
        "evaluated_through_session": evaluated,
        "trigger_session": trigger,
        "strategies": strategies,
        "b4_news": B4_NEWS,
        "sessions": [
            {
                "date": s.date.isoformat(),
                "number": ev.numbers[s.date],
                "status": ev.statuses[s.date].status,
            }
            for s in ev.sessions
        ],  # fmt: skip
    }


# --- the fixed selection: S* and its sample (§7.6) ---------------------------------------
#
# The first evaluation that finds S* writes it ONCE, with its counts and the seal hash of
# every sample day. From then on nothing is re-selected or recounted: a seal or hash
# mismatch found later is only the final run's "integrity failure" (`check_selected_seals`).

SELECTION = "readiness-selection.json"  # under <data>/shadow/
_SELECTION_KEYS = {"m0_sha256", "cat_per_share", "sample", "counts"}


def selection_path(paths: Paths) -> Path:
    return paths.shadow / SELECTION


def load_selection(permit: Permit, rate: Decimal | None) -> dict | None:
    """The fixed selection, or None if S* has never been found. One that is unreadable, or
    was made under another M0 or CAT rate, is an error: it is never silently replaced."""
    path = selection_path(permit.paths)
    if not os.path.lexists(path):
        return None
    refused = GateError("the fixed readiness selection (S*) is unreadable or does not match")
    try:
        document = strictjson.loads(path.read_bytes())
        body = document["body"]
        if set(document) != {"sha256", "body"} or set(body) != _SELECTION_KEYS:
            raise refused
        if document["sha256"] != manifest_hash(body):
            raise refused
        if body["m0_sha256"] != permit.require_m0().sha256:
            raise refused
        if rate is None or Decimal(body["cat_per_share"]) != rate:
            raise refused
        if type(body["counts"]["trigger_session"]) is not int:
            raise refused
    except Exception:
        raise refused from None
    return body


def fix_selection(permit: Permit, ev: Evaluation, summary: dict, rate: Decimal) -> None:
    """Create the selection. `store.write_once` never replaces an existing one."""
    trigger = summary["trigger_session"]
    body = {
        "m0_sha256": permit.require_m0().sha256,
        "cat_per_share": str(rate),
        "sample": [
            {"date": d.isoformat(), "completion_log_sha256": ev.statuses[d].sha256}
            for d in ev.sample_days()
            if ev.numbers[d] <= trigger
        ],
        "counts": summary,
    }
    document = {"sha256": manifest_hash(body), "body": body}
    store.write_once(permit, selection_path(permit.paths), json.dumps(document).encode())


def check_selected_seals(paths: Paths, selection: Mapping) -> None:
    """The final run's integrity check (§7.6), over the fixed sample: every sealed log must
    still match its coverage record, and that must still name the hash fixed with S*."""
    for entry in selection["sample"]:
        day = date.fromisoformat(entry["date"])
        status = sealed.session_status(paths, day, final=True)
        if status.sha256 != entry["completion_log_sha256"]:
            raise sealed.IntegrityFailure(f"integrity failure: sealed log of {day}")


# --- B1 ----------------------------------------------------------------------------------


@exact
def _day_trades(positions: Sequence) -> list[tuple]:
    return [(p.symbol, p.shares, p.entry, p.duration) for p in positions]


def b1(permit: Permit, ev: Evaluation, model: str, strategy: str, costs: Costs) -> dict:
    """B1 matched to strategy Z (§5.2): day -> (P&L, flagged symbols), over the sample days
    of the copy. P&L: for the final run; never printed or logged (§6.2)."""
    feed, sessions = permit.require_m0().exec_feed, {s.date: s for s in ev.sessions}
    positions = ev.qualifying(model, strategy)
    out = {}
    for day in sorted({p.case[0] for p in positions}):
        trades = _day_trades([p for p in positions if p.case[0] == day])
        session = sessions[day]
        holds = {
            symbol: b1_hold(
                sealed.SymbolQuotes(permit.paths, feed, day, symbol),
                session.sigma(session.eligible_bars[0]),
                session.flat,
            )
            for symbol in {t[0] for t in trades}
        }
        out[day] = b1_daily(trades, holds, day, costs)
    return out


# --- the founder's provisional page (D-0031) ---------------------------------------------


class PointQuotes:
    """`fresh_at` for exactly the instants B2 can ask about, from one pass per symbol-day."""

    def __init__(self, permit: Permit, ev: Evaluation, wanted: Mapping[tuple, set]):
        feed = permit.require_m0().exec_feed
        self._at: dict[tuple[str, int], Tick] = {}
        for (day, symbol), instants in wanted.items():
            quotes = sealed.SymbolQuotes(permit.paths, feed, day, symbol)
            for x in instants:
                tick = quotes.at(x)
                if tick is not None and x - tick.t <= 5_000_000_000:
                    self._at[symbol, x] = tick

    def fresh_at(self, symbol: str, x: int) -> Tick | None:
        return self._at.get((symbol, x))


def _bps(dollars: Decimal | float, notional: Decimal) -> float:
    return float(dollars) * 1e4 / float(notional)


def _row(key: tuple, trades: int, values: Sequence[Sequence[float]]) -> dict:
    """`values`: per trade, (gross, spread, fees, model) in bps. Net is what is left."""
    strategy, model, variant = key
    row = {"strategy": strategy, "model": model, "variant": variant, "trades": trades}
    if not values:
        return row | dict.fromkeys(provisional.VALUES)
    means = [sum(column) / len(values) for column in zip(*values, strict=True)]
    gross, spread, fees, model_cost = means
    net = gross - spread - fees - model_cost
    return row | dict(zip(provisional.VALUES, (*means, net), strict=True))


def model_spend(ev: Evaluation, model: str, variant: str) -> float:
    """PROVISIONAL PAGE ONLY (the plan fixes no attribution): the recorded cost of every
    call the strategy depends on, over its sample days. No-news: its no-news price calls.
    News: its with-news calls, the no-news calls of cases that had no with-news call, and
    the headline calls."""
    total = 0.0
    for day in ev.sample_days():
        if ev.numbers[day] > ev.last_number(model) or model not in ev.cost[day]:
            continue
        spent = ev.cost[day][model]
        if variant == NO_NEWS:
            total += sum(spent[NO_NEWS].values())
        else:
            total += sum(spent[WITH_NEWS].values()) + spent["headline"]
            total += sum(v for k, v in spent[NO_NEWS].items() if k not in spent[WITH_NEWS])
    return total


@exact
def _parts(position) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """(gross, spread, fees, notional) in dollars. Gross is mid to mid: from the mid of the
    fill quote to the mid of the exit-reference quote, so gross - spread - fees is net."""
    parts = position.cost_parts()
    net_of_spread = position.shares * (position.exit_price - position.entry)
    return (
        net_of_spread + parts["spread"],
        parts["spread"],
        parts["fees"],
        position.shares * position.entry,
    )


def _simulated_row(key: tuple, positions: Sequence, spend: float) -> dict:
    values = []
    for p in positions:
        gross, spread, fees, notional = _parts(p)
        share = spend / len(positions)
        values.append(
            (_bps(gross, notional), _bps(spread, notional), _bps(fees, notional),
             _bps(share, notional))
        )  # fmt: skip
    return _row(key, len(positions), values)


def _b2_rows(permit: Permit, ev: Evaluation, costs: Costs, replicates: int) -> list[dict]:
    """B2 matched to each decision strategy: Z's count; per-trade means over every trade of
    every accepted replicate."""
    flats = {s.date: s.flat for s in ev.sessions}
    matched, wanted = {}, {}
    for model in PINNED_MODELS:
        cutoff = ev.result.cutoff(model)
        for variant in (NO_NEWS, WITH_NEWS):
            trades = [
                Completed(p.case[0], p.symbol, p.f, p.duration)
                for p in ev.qualifying(model, f"{model}:{variant}")
            ]
            matched[model, variant] = trades
            for t in trades:
                instants = wanted.setdefault((t.session, t.symbol), set())
                for sigma in b2_candidates(t, ev.result.sigmas, flats, cutoff):
                    instants.update((sigma, sigma + t.h))
    book = PointQuotes(permit, ev, wanted)
    rows = []
    for (model, variant), trades in matched.items():
        total, count = [0.0, 0.0, 0.0, 0.0], [0]

        def accept(replicate, total=total, count=count):
            for t in replicate:
                buy = book.fresh_at(t.symbol, t.entry)
                sell = book.fresh_at(t.symbol, t.exit)
                buy_mid = float(buy.bid + buy.ask) / 2
                sell_mid = float(sell.bid + sell.ask) / 2
                notional = float(t.ask) * t.shares
                fees = costs.buy_fees(t.shares) + costs.sell_fees(
                    t.session, t.shares, t.shares * t.bid
                )
                spread = (float(t.ask) - buy_mid) + (sell_mid - float(t.bid))
                total[0] += (sell_mid - buy_mid) * t.shares * 1e4 / notional
                total[1] += spread * t.shares * 1e4 / notional
                total[2] += float(fees) * 1e4 / notional
                count[0] += 1

        if trades:
            run_b2(
                trades,
                ev.result.sigmas,
                flats,
                ev.result.cutoff(model),
                book,
                costs,
                wanted=replicates,
                max_tries=10 * replicates,
                accept=accept,
            )
        values = [[v / count[0] for v in total]] if count[0] else []
        rows.append(_row(("B2", model, variant), len(trades), values))
    return rows


def provisional_document(
    permit: Permit, ev: Evaluation, costs: Costs, replicates: int = 1000
) -> dict:
    """The D-0031 fields. FOR THE FOUNDER'S FILE ONLY: never print, log or reuse it."""
    rows = []
    for strategy, model, variant in provisional.row_keys():
        if strategy == "B2":
            continue
        name = {"decision": f"{model}:{variant}", "B3": "B3", "B4": B4_NAME}[strategy]
        positions = ev.qualifying(model, name)
        spend = model_spend(ev, model, variant) if strategy == "decision" else 0.0
        rows.append(_simulated_row((strategy, model, variant), positions, spend))
    rows += _b2_rows(permit, ev, costs, replicates)
    return provisional.check({"rows": rows})


# --- the command -------------------------------------------------------------------------


def evaluate(
    data: Path,
    calendar,
    now: datetime,
    report: Callable[[str], None] = print,
    symbols: Sequence[str] = SYMBOLS,
    replicates: int = 1000,
) -> int:
    """Process every sealed session. Idempotent: it recomputes and replaces its outputs,
    except the selection of S*, which is made once."""
    permit = authorize(Path(data), smoke=False)
    m0 = permit.require_m0()
    rate = load_m2(permit.paths.root, m0)
    selection = load_selection(permit, rate)
    load_exclusions(permit)  # refuse before anything is computed or written
    # Before M2 the CAT rate is unknown: provisional output counts it as zero.
    costs = Costs(cat_per_share=ZERO if rate is None else rate)
    sessions = calendar_sessions(calendar)
    instant = store.to_ns(now)
    ev = simulate(permit, sessions, instant, costs, symbols)
    if ev is None and selection is None:
        report("nothing to evaluate: no recorded session has been through after-close")
        return 0
    # Counts first, from the simulation alone: nothing provisional can reach them.
    if selection is None:
        summary = counts(ev, sessions, instant, rate is not None, now)
        if summary["trigger_session"] is not None:
            fix_selection(permit, ev, summary, rate)
    else:  # fixed at S*: never re-selected or recounted
        summary = selection["counts"]
    store.write_json(permit, permit.paths.shadow / "readiness.json", summary)
    for line in count_lines(summary):
        report(line)
    if ev is not None:
        document = provisional_document(permit, ev, costs, replicates)
        store.write_private(permit, provisional.encode(document))
        report("the founder's provisional file was replaced (its content is not shown)")
    return 0


def count_lines(summary: Mapping) -> list[str]:
    lines = [f"== {summary['label']} =="]
    for s in summary["sessions"]:
        lines.append(f"session {s['number']} {s['date']}: {s['status']}")
    for s in summary["strategies"]:
        lines.append(
            f"{s['model']}:{s['variant']}: trades {s['trades']}/{summary['trades_target']}, "
            f"sample days {s['sample_days']}/{summary['sample_days_target']}, {s['status']}"
        )
    lines.append(f"B4-news: {summary['b4_news']}")
    if summary["official"]:
        lines.append(f"evaluated through session {summary['evaluated_through_session']}")
        lines.append(f"trigger session S*: {summary['trigger_session']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="evaluate-sessions", description=__doc__, allow_abbrev=False
    )
    default = Path(os.environ.get("TRADEBOT_DATA") or Path(__file__).parents[2] / "data")
    parser.add_argument("--data", type=Path, default=default, help="data directory")
    args = parser.parse_args(argv)
    warnings.simplefilter("ignore")  # a library warning could quote a value
    os.nice(NICE)  # never compete with the recorder
    try:
        now = datetime.now(UTC)
        calendar = AlpacaData().calendar(WINDOW_START, now.astimezone(ET).date())
        return evaluate(args.data, calendar, now)
    except (GateError, sealed.IntegrityFailure) as error:
        print(f"refused: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
    except BaseException as error:  # a message or traceback could hold a price or P&L
        print(f"failed: {type(error).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
