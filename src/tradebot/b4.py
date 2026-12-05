"""B4-no-news, the fitted statistical baseline (edge-test plan §5.5).

Pure functions: rows in, a fit out. Nothing here downloads, prints or writes. The fit is
data-derived, so it is stored only under the gitignored data directory (D-0016).
"""

import hashlib
import json
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

import numpy as np
import sklearn
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss
from sklearn.preprocessing import StandardScaler

from tradebot.features import PLAN_FEATURES
from tradebot.news import SYMBOLS

CS = (0.001, 0.01, 0.1, 1, 10)
LABELS = ["down", "flat", "up"]  # sorted, which is also the order of predict_proba
BLOCKS = 6
HOUR_BINS = 12
SYMBOL_ORDER = tuple(sorted(SYMBOLS))  # C8.2

# §5.5 (stated in plan v1.2): the 12 bins of minutes_since_open are (30k, 30k + 30], so bar i
# is in bin floor(i / 30).
HALF_HOUR_EDGES = "upper_inclusive"


class NotComputable(Exception):
    """§5.5 "not computable". The message is a fixed, publishable reason."""


def label(bid: Decimal, ask: Decimal, later_bid: Decimal, later_ask: Decimal) -> str:
    """`up` if m5 - m0 > w, `down` if < -w, else `flat`, compared exactly."""
    width = ask - bid
    move = (later_bid + later_ask) / 2 - (bid + ask) / 2
    if move > width:
        return "up"
    return "down" if move < -width else "flat"


def half_hour_bin(minutes_since_open: int) -> int:
    """0-based: minutes (30, 60] are bin 0, which is bars 30..59."""
    index = (int(minutes_since_open) - 1) // 30 - 1
    if not 0 <= index < HOUR_BINS:
        raise ValueError("minutes_since_open is outside the eligible range")
    return index


def design(features: Sequence[dict], symbols: Sequence[str]) -> np.ndarray:
    """The 30 inputs, unscaled: 8 continuous, 12 half-hour bins, 10 symbols."""
    width = len(PLAN_FEATURES)
    out = np.zeros((len(features), width + HOUR_BINS + len(SYMBOL_ORDER)))
    for n, (row, symbol) in enumerate(zip(features, symbols, strict=True)):
        out[n, :width] = [row[name] for name in PLAN_FEATURES]
        out[n, width + half_hour_bin(row["minutes_since_open"])] = 1.0
        out[n, width + HOUR_BINS + SYMBOL_ORDER.index(symbol)] = 1.0
    return out


@dataclass(frozen=True)
class Scaler:
    """StandardScaler on the continuous columns; a zero-variance column becomes 0."""

    mean: np.ndarray
    scale: np.ndarray
    constant: np.ndarray  # bool: this column was constant in the fitting rows

    @classmethod
    def fit(cls, x: np.ndarray) -> "Scaler":
        continuous = x[:, : len(PLAN_FEATURES)]
        fitted = StandardScaler().fit(continuous)
        return cls(fitted.mean_, fitted.scale_, np.ptp(continuous, axis=0) == 0)

    def apply(self, x: np.ndarray) -> np.ndarray:
        out = x.copy()
        width = len(PLAN_FEATURES)
        scaled = (out[:, :width] - self.mean) / self.scale
        scaled[:, self.constant] = 0.0
        out[:, :width] = scaled
        return out


def _model(c: float) -> LogisticRegression:
    return LogisticRegression(C=c, penalty="l2", solver="lbfgs", max_iter=2000)


def _train(x: np.ndarray, y: np.ndarray, c: float) -> tuple[Scaler, LogisticRegression, int]:
    scaler = Scaler.fit(x)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model = _model(c).fit(scaler.apply(x), y)
    return scaler, model, sum(issubclass(w.category, ConvergenceWarning) for w in caught)


def blocks(sessions: int) -> list[range]:
    """6 consecutive session blocks of floor(n/6); the last takes the remainder."""
    size = sessions // BLOCKS
    starts = [k * size for k in range(BLOCKS)]
    return [range(a, b) for a, b in zip(starts, starts[1:] + [sessions], strict=True)]


@dataclass(frozen=True)
class Fit:
    c: float
    scaler: Scaler
    model: LogisticRegression
    folds_used: int
    convergence_warnings: int

    def score(self, features: Sequence[dict], symbols: Sequence[str]) -> np.ndarray:
        """P(up)."""
        if not features:
            return np.zeros(0)
        x = self.scaler.apply(design(features, symbols))
        return self.model.predict_proba(x)[:, list(self.model.classes_).index("up")]

    def document(self) -> dict:
        """Everything that determines a score; floats keep every bit (JSON repr)."""
        return {
            "sklearn": sklearn.__version__,
            "C": self.c,
            "half_hour_edges": HALF_HOUR_EDGES,
            "features": list(PLAN_FEATURES),
            "symbols": list(SYMBOL_ORDER),
            "classes": [str(c) for c in self.model.classes_],
            "mean": self.scaler.mean.tolist(),
            "scale": self.scaler.scale.tolist(),
            "constant": [bool(v) for v in self.scaler.constant],
            "coef": self.model.coef_.tolist(),
            "intercept": self.model.intercept_.tolist(),
        }


def document_hash(document: dict) -> str:
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def frozen(document: dict, expected_hash: str) -> Fit:
    """The stored fit, rebuilt exactly, or ValueError: the file must hash to what M0
    records, and be of this code's inputs and scikit-learn version."""
    if document_hash(document) != expected_hash:
        raise ValueError("the B4 coefficients do not match the hash in M0")
    expected = {
        "sklearn": sklearn.__version__,
        "half_hour_edges": HALF_HOUR_EDGES,
        "features": list(PLAN_FEATURES),
        "symbols": list(SYMBOL_ORDER),
        "classes": LABELS,
    }
    if any(document[name] != value for name, value in expected.items()):
        raise ValueError("the B4 fit is not of these inputs and this scikit-learn")
    scaler = Scaler(
        np.asarray(document["mean"], dtype=float),
        np.asarray(document["scale"], dtype=float),
        np.asarray(document["constant"], dtype=bool),
    )
    model = _model(document["C"])
    model.classes_ = np.asarray(document["classes"])
    model.coef_ = np.asarray(document["coef"], dtype=float)
    model.intercept_ = np.asarray(document["intercept"], dtype=float)
    model.n_features_in_ = model.coef_.shape[1]
    return Fit(document["C"], scaler, model, 0, 0)


def fit(
    x: np.ndarray,
    y: Sequence[str],
    session_of_row: Sequence[int],
    sessions: int,
    cs: Sequence[float] = CS,
) -> Fit:
    """Choose C by forward folds over session blocks, then refit on every row.

    `session_of_row` is the index (0 .. sessions - 1) of each row's session among ALL
    training sessions, including sessions that gave no row.
    """
    y = np.asarray(y)
    where = np.asarray(session_of_row)
    if set(y.tolist()) != set(LABELS):
        raise NotComputable("a class is missing from the training rows")
    parts = blocks(sessions)
    losses: dict[float, list[float]] = {c: [] for c in cs}
    unconverged = 0
    for k in range(1, BLOCKS):  # fit on blocks 1..k, score block k + 1
        train = where < parts[k].start
        check = (where >= parts[k].start) & (where < parts[k].stop)
        if set(y[train].tolist()) != set(LABELS) or not check.any():
            continue
        for c in cs:
            scaler, model, warned = _train(x[train], y[train], c)
            probabilities = model.predict_proba(scaler.apply(x[check]))
            losses[c].append(float(log_loss(y[check], probabilities, labels=LABELS)))
            unconverged += warned
    used = len(next(iter(losses.values())))
    if not used:
        raise NotComputable("every fold was skipped")
    best = min(cs, key=lambda c: (float(np.mean(losses[c])), c))  # a tie: the smaller C
    scaler, model, warned = _train(x, y, best)
    return Fit(best, scaler, model, used, unconverged + warned)
