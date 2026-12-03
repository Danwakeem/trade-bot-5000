"""When M1 is sealed (§6.2) and when the test runs (§7.6), as pure rules over counts.

This module reads no data and no manifest and computes no P&L: running real readiness
evaluations is a later task. Sessions are numbered from 1 (2026-11-17 is session 1).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

DEADLINE_SESSION = 60  # D60
MIN_TRADES = 300
MIN_SAMPLE_DAYS = 20
RETRIES = 5

READY = "ready"
FROZEN_READY = "frozen-final: ready"
FROZEN_SHORT = "not tested (insufficient sample after freeze)"
DEADLINE_SHORT = "not tested (insufficient sample)"
NOT_FITTED = "not computable (not fitted by the deadline)"
NO_NEWS_DATA = "not computable (no news data)"


@dataclass(frozen=True)
class SessionState:
    shadow: bool
    # The retry that completed the execution download: 0 is the first attempt, k the
    # retry after the close of the k-th later session; None is never.
    completed_on_retry: int | None = 0


def download_status(state: SessionState, number: int, closed: int) -> bool | None:
    """For session `number` once session `closed` has closed: True is complete, False is
    resolved as failed (excluded), None is still unresolved.
    """
    done = state.completed_on_retry
    if done is not None and done <= RETRIES and closed >= number + done:
        return True
    return False if closed >= number + RETRIES else None


@dataclass(frozen=True)
class Progress:
    """One decision strategy's counts at an evaluation."""

    trades: int  # qualifying trades (§7.1)
    sample_days: int
    frozen_in: int | None = None  # number of the session containing Φ_m
    not_tested: str | None = None


def settle(progress: Progress, number: int) -> str | None:
    """The status at evaluation `number`; None is not yet settled."""
    if progress.not_tested:
        return f"not tested ({progress.not_tested})"
    enough = progress.trades >= MIN_TRADES and progress.sample_days >= MIN_SAMPLE_DAYS
    if progress.frozen_in is not None and progress.frozen_in <= number:
        return FROZEN_READY if enough else FROZEN_SHORT
    return READY if enough else None


@dataclass(frozen=True)
class Readiness:
    evaluated: tuple[int, ...]  # session numbers, in the order run
    counts: Mapping[int, Mapping[str, Progress]]
    trigger: int | None  # S*
    statuses: Mapping[str, str]


def readiness(
    sessions: Sequence[SessionState],
    closed: int,
    *,
    m2: bool,
    evaluate: Callable[[int], Mapping[str, Progress]],
) -> Readiness:
    """Run every evaluation that can run once session `closed` has closed.

    `evaluate(k)` simulates all sessions up to k from scratch and returns counts only.
    """
    evaluated: list[int] = []
    counts: dict[int, Mapping[str, Progress]] = {}
    for number in range(1, min(closed, len(sessions), DEADLINE_SESSION) + 1):
        if not m2:
            break
        state = sessions[number - 1]
        if state.shadow and download_status(state, number, closed) is None:
            break
        counts[number] = evaluate(number)
        evaluated.append(number)
        statuses = {name: settle(p, number) for name, p in counts[number].items()}
        if number == DEADLINE_SESSION:
            statuses = {n: s or DEADLINE_SHORT for n, s in statuses.items()}
        if all(statuses.values()):
            return Readiness(tuple(evaluated), counts, number, statuses)
    return Readiness(tuple(evaluated), counts, None, {})


@dataclass(frozen=True)
class SealedM1:
    at: int  # nanoseconds
    entries: Mapping[str, str]


def seal_m1(
    models: Sequence[str],
    records: Mapping[str, tuple[int, str]],  # model -> (time recorded, fit or terminal record)
    *,
    now: int,
    d60_close: int,
    m0_at: int,
    news_entitled: bool,
) -> SealedM1 | None:
    """M1 as sealed by `now`, or None. Records made after the seal change nothing."""
    if not news_entitled:
        return SealedM1(m0_at, dict.fromkeys(models, NO_NEWS_DATA)) if now >= m0_at else None
    if all(m in records for m in models):
        complete = max(records[m][0] for m in models)
        if complete <= min(now, d60_close):
            return SealedM1(complete, {m: records[m][1] for m in models})
    if now < d60_close:
        return None
    entries = {
        m: records[m][1] if m in records and records[m][0] <= d60_close else NOT_FITTED
        for m in models
    }
    return SealedM1(d60_close, entries)


def can_run(*, m0: bool, m2: bool, trigger: int | None, m1: SealedM1 | None) -> bool:
    return m0 and m2 and trigger is not None and m1 is not None
