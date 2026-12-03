"""Fees of the edge-test plan, §4.3. The spread is not a fee: it is paid by the fill prices.

The CAT per-share rate is recorded by the founder in manifest M2 (§6.2). It has no
default here: nothing can be simulated for the test without stating it.
"""

import math
from dataclasses import dataclass
from datetime import date

SEC_RATE = 20.60 / 1_000_000  # per dollar of sale proceeds
TAF_PER_SHARE = 0.000195
TAF_MAX = 9.79  # per trade


def floor_cent(value: float) -> float:
    # round() first: float64 noise (4991.999999999999 cents) must not move a cent.
    return math.floor(round(value * 100, 6)) / 100


def ceil_cent(value: float) -> float:
    return math.ceil(round(value * 100, 6)) / 100


@dataclass(frozen=True)
class Costs:
    cat_per_share: float
    # (effective date, rate): a newly published SEC rate applies from its effective date.
    sec_rates: tuple[tuple[date, float], ...] = ((date.min, SEC_RATE),)

    def __post_init__(self):
        cat = self.cat_per_share
        if cat is None or not (math.isfinite(cat) and cat >= 0):
            raise ValueError("the CAT per-share rate is required (manifest M2, plan §4.3)")

    def buy_fees(self, shares: float) -> float:
        return shares * self.cat_per_share

    def sell_fees(self, day: date, shares: float, proceeds: float) -> float:
        """Unrounded. A strategy's daily total is rounded up to the cent (`ceil_cent`)."""
        sec_rate = max(r for r in self.sec_rates if r[0] <= day)[1]
        taf = min(shares * TAF_PER_SHARE, TAF_MAX)
        return proceeds * sec_rate + taf + shares * self.cat_per_share
