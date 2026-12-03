"""Money and the fees of the edge-test plan, §4.3. The spread is not a fee: it is paid by
the fill prices.

Prices, sizes and money are `Decimal` from the moment they enter (`money`): a float is
refused, never converted. There is no float path for a price or a size (rule C5).
Features and scores stay float64. A value is rounded only where the plan says so (the stop,
the target, a day's fees), and only once. Arithmetic runs at 50 digits with `Inexact`
trapped (rule C5): an inexact result anywhere but a listed rounding point stops the run.

The CAT per-share rate is recorded by the founder in manifest M2 (§6.2). It has no
default here: nothing can be simulated for the test without stating it.
"""

from dataclasses import dataclass
from datetime import date
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from functools import wraps

ZERO = Decimal(0)
CENT = Decimal("0.01")
SEC_RATE = Decimal("0.0000206")  # per dollar of sale proceeds
TAF_PER_SHARE = Decimal("0.000195")
TAF_MAX = Decimal("9.79")  # per trade


_ERRORS = [InvalidOperation, DivisionByZero, Overflow]
MONEY = Context(prec=50, rounding=ROUND_HALF_EVEN, traps=[*_ERRORS, Inexact])
# Only for the rounding points of rule C5: the cent roundings and the B1/B2 divisions.
ROUNDING = Context(prec=50, rounding=ROUND_HALF_EVEN, traps=_ERRORS)
MAX_DIGITS, MAX_PLACES = 20, 10  # a price or size beyond these is invalid


def within_limits(value: Decimal) -> bool:
    """Finite, at most 20 significant digits and 10 decimal places, as written."""
    if not value.is_finite():
        return False
    _, digits, exponent = value.as_tuple()
    return len(digits) <= MAX_DIGITS and -exponent <= MAX_PLACES


def exact(function):
    """Run `function` in the money context, whatever context the caller has."""

    @wraps(function)
    def wrapper(*args, **kwargs):
        with localcontext(MONEY):
            return function(*args, **kwargs)

    return wrapper


def money(value: Decimal, what: str) -> Decimal:
    """`value` itself, or a TypeError: the type boundary for prices and money."""
    if not isinstance(value, Decimal):
        raise TypeError(f"{what} must be a Decimal, not {type(value).__name__} (rule C5)")
    return value


def size(value: int, what: str = "a share count") -> int:
    """Shares, quote sizes and bar volumes are whole Python ints: not Decimal, float or bool."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what} must be an int, not {type(value).__name__} (rule C5)")
    if value < 0 or value >= 10**MAX_DIGITS:
        raise ValueError(f"{what} must be a non-negative whole number of at most 20 digits")
    return value


def floor_cent(value: Decimal) -> Decimal:
    money(value, "a value to round")
    with localcontext(ROUNDING):
        return value.quantize(CENT, rounding=ROUND_FLOOR)


def ceil_cent(value: Decimal) -> Decimal:
    money(value, "a value to round")
    with localcontext(ROUNDING):
        return value.quantize(CENT, rounding=ROUND_CEILING)


@dataclass(frozen=True)
class Costs:
    cat_per_share: Decimal
    # (effective date, rate): a newly published SEC rate applies from its effective date.
    sec_rates: tuple[tuple[date, Decimal], ...] = ((date.min, SEC_RATE),)

    def __post_init__(self):
        object.__setattr__(self, "sec_rates", tuple((day, rate) for day, rate in self.sec_rates))
        if self.cat_per_share is None:
            raise ValueError("the CAT per-share rate is required (manifest M2, plan §4.3)")
        rates = [self.cat_per_share, *(rate for _, rate in self.sec_rates)]
        for rate in rates:
            if not (money(rate, "a fee rate").is_finite() and rate >= 0):
                raise ValueError("fee rates must be finite and not negative")

    @exact
    def buy_fees(self, shares: int) -> Decimal:
        return size(shares) * self.cat_per_share

    @exact
    def sell_fees(self, day: date, shares: int, proceeds: Decimal) -> Decimal:
        """Unrounded. A strategy's daily total is rounded up to the cent (`ceil_cent`)."""
        money(proceeds, "sale proceeds")
        size(shares)
        sec_rate = max(r for r in self.sec_rates if r[0] <= day)[1]
        taf = min(shares * TAF_PER_SHARE, TAF_MAX)
        return proceeds * sec_rate + taf + shares * self.cat_per_share
