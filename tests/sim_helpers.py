"""Builders for the synthetic §4.1 cases. All symbols and prices are invented."""

from datetime import date

from tradebot.costs import Costs
from tradebot.sessions import MS, SEC, Session, et_ns
from tradebot.simulator import MATCH, MISMATCH, Answer, Case, Copy, OpenReadings, Simulator
from tradebot.strategies import NO_NEWS, ModelStrategy, Momentum, Threshold
from tradebot.support import Tick

DAY = date(2026, 11, 17)
SESSION = Session(DAY)
M1, M2 = "typesafe/jev-1.14", "cloudflare/clef-flash"
ABOVE_HALF = Threshold(0.5, strict=True)
FREE_CAT = Costs(cat_per_share=0.0)
# The tests' choice for the points the plan leaves open; not a decision.
READINGS = OpenReadings(
    exit_check="account",
    check_taus="all_bars",
    deferred_freeze="scheduled",
    imputed_sell_fees=True,
)


def at(clock: str) -> int:
    return et_ns(DAY, clock)


def bar(tau: str) -> int:
    """The index of the bar whose decision time is `tau`."""
    return (at(tau) - SESSION.open) // (60 * SEC) - 1


def tick(clock: str, bid: float, ask: float, symbol: str = "FAKE", **extra) -> Tick:
    return Tick(at(clock), symbol, bid, ask, **extra)


def case(tau="10:15:00", symbol="FAKE", bid=49.98, ask=50.02, vol=4.0, quote=None, **extra) -> Case:
    quote = quote or Tick(at(tau) - 1800 * MS, symbol, bid, ask)
    return Case(DAY, bar(tau), symbol, quote, vol, **extra)


def answer(
    subject: Case,
    score=0.55,
    model=M1,
    variant=NO_NEWS,
    *,
    sent=None,
    received=None,
    kind=MATCH,
    order=0,
) -> Answer:
    """By default sent at kappa and received 600 ms later."""
    kappa = SESSION.kappa(subject.i)
    sent = kappa if sent is None else sent
    received = kappa + 600 * MS if received is None else received
    return Answer(
        received, sent, order, model, kind, score if kind == MATCH else None, subject.key, variant
    )


def news_answer(sent: str, received: str, model=M1, kind=MISMATCH) -> Answer:
    return Answer(at(received), at(sent), 0, model, kind)


def only_copy(model=M1, momentum=None) -> Copy:
    strategies = [ModelStrategy(model, False, ABOVE_HALF)]
    if momentum is not None:
        strategies.append(Momentum(momentum))
    return Copy(model, model, tuple(strategies))


def name(model=M1) -> str:
    return f"{model}:{NO_NEWS}"


def simulator(
    ticks=(),
    cases=(),
    answers=None,
    copies=None,
    costs=FREE_CAT,
    models=(M1, M2),
    sessions=(SESSION,),
    readings=READINGS,
    **options,
) -> Simulator:
    """Without `answers`, every case gets a passing answer from every copy's model."""
    cases = list(cases)
    copies = copies or [only_copy()]
    if answers is None:
        answers = [answer(c, model=m.model) for c in cases for m in copies]
    return Simulator(
        sessions=sessions,
        ticks=ticks,
        cases=cases,
        answers=answers,
        copies=copies,
        costs=costs,
        readings=readings,
        models=models,
        **options,
    )


def positions(result, model=M1, copy=None):
    return result.positions(copy or model, name(model))


def one(result, **where):
    (position,) = positions(result, **where)
    return position
