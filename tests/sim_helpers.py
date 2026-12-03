"""Builders for the synthetic §4.1 cases. All symbols and prices are invented."""

from datetime import date
from decimal import Decimal

from tradebot.costs import Costs, within_limits
from tradebot.sessions import MS, SEC, Session, et_ns
from tradebot.simulator import MATCH, MISMATCH, Answer, Case, Copy, Simulator
from tradebot.strategies import NO_NEWS, ModelStrategy, Momentum, Threshold
from tradebot.support import Tick

DAY = date(2026, 11, 17)
SESSION = Session(DAY)
M1, M2 = "typesafe/jev-1.14", "cloudflare/clef-flash"
ABOVE_HALF = Threshold(0.5, strict=True)
FREE_CAT = Costs(cat_per_share=Decimal(0))


def D(value) -> Decimal:
    """A test's price or amount, as the decimal it is written as."""
    if isinstance(value, Decimal):
        return value
    out = Decimal(str(value))
    # Float noise (41.400000000000006) would make a quote silently invalid.
    assert not (isinstance(value, float) and out.is_finite()) or within_limits(out), value
    return out


def quote_tick(t, symbol, bid, ask, received=None) -> Tick:
    return Tick(t, symbol, D(bid), D(ask), received)


def at(clock: str) -> int:
    return et_ns(DAY, clock)


def bar(tau: str) -> int:
    """The index of the bar whose decision time is `tau`."""
    return (at(tau) - SESSION.open) // (60 * SEC) - 1


def tick(clock: str, bid: float, ask: float, symbol: str = "FAKE", **extra) -> Tick:
    return quote_tick(at(clock), symbol, bid, ask, **extra)


def case(tau="10:15:00", symbol="FAKE", bid=49.98, ask=50.02, vol=4.0, quote=None, **extra) -> Case:
    quote = quote or quote_tick(at(tau) - 1800 * MS, symbol, bid, ask)
    extra.setdefault("written_at", at(tau) + 700 * MS if extra.get("computed", True) else None)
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
        models=models,
        **options,
    )


def positions(result, model=M1, copy=None):
    return result.positions(copy or model, name(model))


def one(result, **where):
    (position,) = positions(result, **where)
    return position
