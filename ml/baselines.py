"""Baselines the ML model must beat (docs/MODEL.md, M4).

  Climatology       each cell's past fire rate for that calendar month, pulled toward the
                    month-wide rate so cells with few fires do not get 0 or extreme values
  Heuristic         the prototype's FWI-style score (backend/sentinel.py), fed with ERA5-Land:
                    max temperature, minimum humidity, max wind
  Logistic          a straight-line (logistic regression) model on all features
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


class Climatology:
    """rate(cell, month) = (fires + k * month_rate) / (days + k), counted with sampling weights."""

    def __init__(self, pseudo_days: float):
        self.k = float(pseudo_days)

    def fit(self, cell_id, month, fire, weight):
        df = pd.DataFrame({"c": cell_id, "m": month, "f": np.asarray(fire) * np.asarray(weight), "w": weight})
        mon = df.groupby("m")[["f", "w"]].sum()
        self.month_rate_ = mon["f"] / mon["w"]
        cm = df.groupby(["c", "m"])[["f", "w"]].sum()
        prior = self.month_rate_.reindex(cm.index.get_level_values("m")).to_numpy()
        self.rate_ = (cm["f"] + self.k * prior) / (cm["w"] + self.k)
        return self

    def predict(self, cell_id, month) -> np.ndarray:
        idx = pd.MultiIndex.from_arrays([np.asarray(cell_id), np.asarray(month)], names=["c", "m"])
        out = self.rate_.reindex(idx).to_numpy(dtype=np.float64, copy=True)
        missing = np.isnan(out)                                   # a cell-month not seen in training
        out[missing] = self.month_rate_.reindex(np.asarray(month)[missing]).to_numpy()
        return out


def heuristic_score(tmax_c, rh_min_pct, wind_max_ms) -> np.ndarray:
    """Same formula as backend/sentinel.compute_risk_score, for whole arrays (wind in m/s here,
    km/h there). The prototype rounds to 3 decimals; that rounding is kept so scores match."""
    temp = np.clip((np.asarray(tmax_c) - 10) / 30, 0, 1)
    dry = np.clip((100 - np.asarray(rh_min_pct)) / 100, 0, 1)
    wind = np.clip(np.asarray(wind_max_ms) * 3.6 / 40, 0, 1)
    return np.round(np.clip(0.4 * temp + 0.4 * dry + 0.2 * wind, 0, 1), 3)


def logistic_model(C: float, max_iter: int, seed: int):
    """Missing values filled with the training median, features scaled, then logistic regression."""
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                         LogisticRegression(C=C, max_iter=max_iter, random_state=seed))


def persistence_score(df) -> np.ndarray:
    """No-model rule: more fire cell-days nearby in the previous days ranks higher; ties are broken by
    the cell's average fire days in earlier seasons (always < 1 of the main key)."""
    hist = df["fire_rate_prior_seasons"].fillna(0).to_numpy(np.float64)
    return df["nbr_fire_recent"].to_numpy(np.float64) + hist / (hist.max() + 1.0)
