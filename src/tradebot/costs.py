"""Money and the fees of the edge-test plan, §4.3. The spread is not a fee: it is paid by
the fill prices.

Money is exact: `Decimal`, never rounded by binary floating point. A value is rounded only
where the plan says so (the stop, the target, a day's fees), and only once. Inexact
intermediates use a 50-digit, half-even context (plan §4.1 rule C5): see `exact`.

The CAT per-share rate is recorded by the founder in manifest M2 (§6.2). It has no
default here: nothing can be simulated for the test without stating it.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Context, Decimal, localcontext
from functools import wraps

ZERO = Decimal(0)
CENT = Decimal("0.01")
SEC_RATE = Decimal("0.0000206")  # per dollar of sale proceeds
TAF_PER_SHARE = Decimal("0.000195")
TAF_MAX = Decimal("9.79")  # per trade


MONEY = Context(prec=50, rounding=ROUND_HALF_EVEN)


def exact(function):
    """Run `function` in the money context, whatever context the caller has."""

    @wraps(function)
    def wrapper(*args, **kwargs):
        with localcontext(MONEY):
            return function(*args, **kwargs)

    return wrapper


def dec(value: float | int | str | Decimal) -> Decimal:
    """The exact decimal a value was written as: a float's shortest form (50.02), not
    its binary expansion (50.0200000000000031...).
    """
    if isinstance(value, Decimal):
        return value
    return Decimal(value) if isinstance(value, int | str) else Decimal(repr(float(value)))


@exact
def floor_cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_FLOOR)


@exact
def ceil_cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_CEILING)


@dataclass(frozen=True)
class Costs:
    cat_per_share: Decimal | float | str
    # (effective date, rate): a newly published SEC rate applies from its effective date.
    sec_rates: tuple[tuple[date, Decimal], ...] = ((date.min, SEC_RATE),)

    def __post_init__(self):
        if self.cat_per_share is not None:
            cat = dec(self.cat_per_share)
            if cat.is_finite() and cat >= 0:
                object.__setattr__(self, "cat_per_share", cat)
                return
        raise ValueError("the CAT per-share rate is required (manifest M2, plan §4.3)")

    @exact
    def buy_fees(self, shares: int) -> Decimal:
        return shares * self.cat_per_share

    @exact
    def sell_fees(self, day: date, shares: int, proceeds: Decimal) -> Decimal:
        """Unrounded. A strategy's daily total is rounded up to the cent (`ceil_cent`)."""
        sec_rate = max(r for r in self.sec_rates if r[0] <= day)[1]
        taf = min(shares * TAF_PER_SHARE, TAF_MAX)
        return proceeds * dec(sec_rate) + taf + shares * self.cat_per_share
