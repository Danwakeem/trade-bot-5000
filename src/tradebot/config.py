"""Run configuration. Thresholds and stop/target distances are NOT decided (see
docs/decisions/OPEN.md), so there are no defaults for them: a run must state them.
"""

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

from tradebot.decision import PINNED_MODELS


@dataclass(frozen=True)
class Config:
    symbols: tuple[str, ...]
    model: str
    feed: str  # which market data feed produced the results (D-0010)
    use_news: bool
    quantity: int
    stop_loss_frac: float
    take_profit_frac: float
    thresholds: dict[str, float]  # per model; a model without one never trades
    news_material_threshold: float

    def __post_init__(self):
        def inside(value, low, high) -> bool:
            return math.isfinite(value) and low < value < high

        if self.model not in PINNED_MODELS:
            raise ValueError("model is not one of the pinned panel IDs (D-0004)")
        if not self.symbols or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols must be a non-empty list without repeats")
        if not isinstance(self.quantity, int) or self.quantity <= 0:
            raise ValueError("quantity must be a positive whole number")
        if not inside(self.stop_loss_frac, 0, 1) or not inside(self.take_profit_frac, 0, 1):
            raise ValueError("stop_loss_frac and take_profit_frac must be between 0 and 1")
        if not all(inside(t, 0, 1) for t in self.thresholds.values()):
            raise ValueError("thresholds must be between 0 and 1")
        if not inside(self.news_material_threshold, 0, 1):
            raise ValueError("news material threshold must be between 0 and 1")


def load_config(path: Path) -> Config:
    raw = tomllib.loads(path.read_text())
    return Config(
        symbols=tuple(raw["symbols"]),
        model=raw["model"],
        feed=raw["feed"],
        use_news=raw["use_news"],
        quantity=raw["trade"]["quantity"],
        stop_loss_frac=raw["trade"]["stop_loss_frac"],
        take_profit_frac=raw["trade"]["take_profit_frac"],
        thresholds=dict(raw["thresholds"]),
        news_material_threshold=raw["news"]["material_threshold"],
    )
