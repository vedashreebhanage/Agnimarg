"""Calibration methods and scores (Phase 3). Pure numpy/scikit-learn: no data files needed, so every method is unit-tested.

A model's raw score ranks cells well but its numbers are not probabilities. A calibrator maps score -> probability.
Methods (all take raw scores in 0..1 or any real score, labels 0/1 and optional row weights):
  isotonic   a step-shaped curve; flexible but needs plenty of fire rows and can be jumpy (what train.py uses today)
  platt      a smooth S-curve with two numbers; robust with few fires
  beta       three-number curve that can bend more than Platt; fits scores already in (0,1)
  shift      keep a calibrator but rescale odds so the average probability matches a season's actual fire rate
             (useful when one year is much busier or quieter than the calibration year)
Scores: Brier, log loss, and expected calibration error (ECE) over equal-count bins.
`compare` fits every method on earlier seasons and scores them on a later one: the honest way to choose."""
from __future__ import annotations

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

EPS = 1e-6


def _w(y, w):
    return np.ones(len(y)) if w is None else np.asarray(w, dtype=float)


def brier(y, p, w=None) -> float:
    y, p, w = np.asarray(y, float), np.asarray(p, float), _w(y, w)
    return float(np.average((p - y) ** 2, weights=w))


def log_loss(y, p, w=None) -> float:
    y, p = np.asarray(y, float), np.clip(np.asarray(p, float), EPS, 1 - EPS)
    return float(np.average(-(y * np.log(p) + (1 - y) * np.log(1 - p)), weights=_w(y, w)))


def ece(y, p, w=None, bins: int = 10) -> float:
    """Weighted average gap between predicted and observed fire rate, over `bins` equal-count groups of the prediction."""
    y, p, w = np.asarray(y, float), np.asarray(p, float), _w(y, w)
    order = np.argsort(p, kind="stable")
    total, out = w.sum(), 0.0
    for idx in np.array_split(order, bins):
        if len(idx) == 0:
            continue
        ww = w[idx]
        out += ww.sum() / total * abs(np.average(p[idx], weights=ww) - np.average(y[idx], weights=ww))
    return float(out)


class Isotonic:
    name = "isotonic"

    def fit(self, s, y, w=None):
        self.m = IsotonicRegression(y_min=0.0, y_max=1.0, increasing=True, out_of_bounds="clip").fit(s, y, sample_weight=w)
        return self

    def predict(self, s):
        return np.asarray(self.m.predict(s))


class Platt:
    name = "platt"

    def fit(self, s, y, w=None):
        self.m = LogisticRegression(C=1e6, max_iter=1000).fit(np.asarray(s, float).reshape(-1, 1), y, sample_weight=w)
        return self

    def predict(self, s):
        return self.m.predict_proba(np.asarray(s, float).reshape(-1, 1))[:, 1]


class Beta:
    """p = sigmoid(a*ln(s) - b*ln(1-s) + c): Platt on the log-odds pieces, so the curve can bend (Kull et al. 2017)."""
    name = "beta"

    @staticmethod
    def _x(s):
        s = np.clip(np.asarray(s, float), EPS, 1 - EPS)
        return np.column_stack([np.log(s), -np.log(1 - s)])

    def fit(self, s, y, w=None):
        self.m = LogisticRegression(C=1e6, max_iter=1000).fit(self._x(s), y, sample_weight=w)
        return self

    def predict(self, s):
        return self.m.predict_proba(self._x(s))[:, 1]


class Shift:
    """Wrap a fitted calibrator and rescale its odds so the mean probability on `s_new` equals the base rate `rate`."""
    name = "shift"

    def __init__(self, base):
        self.base = base
        self.k = 1.0

    def fit_rate(self, s_new, rate: float):
        p = np.clip(self.base.predict(s_new), EPS, 1 - EPS)
        lo, hi = -20.0, 20.0                       # solve for log-odds shift by bisection (monotone in the shift)
        for _ in range(60):
            mid = (lo + hi) / 2
            q = 1 / (1 + np.exp(-(np.log(p / (1 - p)) + mid)))
            lo, hi = (mid, hi) if q.mean() < rate else (lo, mid)
        self.k = (lo + hi) / 2
        return self

    def predict(self, s):
        p = np.clip(self.base.predict(s), EPS, 1 - EPS)
        return 1 / (1 + np.exp(-(np.log(p / (1 - p)) + self.k)))


METHODS = {"isotonic": Isotonic, "platt": Platt, "beta": Beta}


def compare(fit_s, fit_y, fit_w, test_s, test_y, test_w=None) -> list[dict]:
    """Fit each method on the earlier seasons, score on the later one. Sorted best (lowest log loss) first."""
    rows = []
    for name, cls in METHODS.items():
        p = cls().fit(fit_s, fit_y, fit_w).predict(test_s)
        rows.append({"method": name, "brier": brier(test_y, p, test_w), "log_loss": log_loss(test_y, p, test_w),
                     "ece": ece(test_y, p, test_w), "mean_p": float(np.average(p, weights=_w(test_y, test_w)))})
    return sorted(rows, key=lambda r: r["log_loss"])


def bands(p, edges=(0.5, 1, 2, 5)) -> list[str]:
    """Plain-language bands for people who cannot read '0.7 %': thresholds are in percent daily fire chance per 1 km cell."""
    names = ["very low", "low", "moderate", "high", "very high"]
    return [names[int(np.searchsorted(edges, x * 100, side="right"))] for x in np.asarray(p, float)]
