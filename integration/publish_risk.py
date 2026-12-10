"""Publish one day's fire-risk map for the website (docs/MODEL.md B1: batch job writes, the API only reads).

Reads a finished model folder (lightgbm.txt + calibrators.joblib), scores every forest cell on one date
from the season tables, and writes `risk.json` next to the other published files.

IMPORTANT: until a forecast-weather source is chosen (open decision 2), the only dates that can be scored
are ones in the training tables, so this is a BACKTEST, not a forecast. The file says so (`"live": false`)
and the threat-cone code ignores it unless AGNIMARG_ALLOW_BACKTEST_RISK=1. Pass --live only when the table
row for today was built from forecast weather.

Usage:  python -m integration.publish_risk config/uttarakhand.yaml <models/vYYYYMMDD-HHMM> 2026-04-20 [--live]
"""
from __future__ import annotations

import glob
import json
import os
import sys
from datetime import datetime

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd

from imagery.grid import load_config
from integration.publish_web import cell_squares, write_json
from ml.build_table import season_of
from ml.train import feature_list

LIMITS = ("Probabilities come from a model trained on satellite-detected fires, so small, cloud-covered and canopy fires "
          "are under-represented. They rank cells well but are modest in absolute terms and run low in busy seasons. "
          "Use them to order patrols, not to promise where fire will or will not occur.")


def risk_document(cell_ids, lon, lat, prob, district_index, districts, date, model_version, live: bool) -> dict:
    """Pure function: arrays in, the published JSON structure out."""
    prob = np.asarray(prob, dtype=np.float64)
    if not ((prob >= 0).all() and (prob <= 1).all()):
        raise ValueError("probabilities must be between 0 and 1")
    n = len(prob)
    if not (len(cell_ids) == len(lon) == len(lat) == len(district_index) == n):
        raise ValueError("all columns must have the same length")
    return {
        "date": str(date), "model_version": model_version, "live": bool(live),
        "source": "live forecast weather" if live else "BACKTEST on a date in the training tables, not a forecast",
        "limits": LIMITS, "districts": list(districts), "built_at": datetime.now().isoformat(timespec="seconds"),
        "format": "[cell_id, district index, lon, lat, probability of a fire on this date]",
        "cells": [[int(c), int(d), round(float(x), 5), round(float(y), 5), round(float(p), 5)]
                  for c, d, x, y, p in zip(cell_ids, district_index, lon, lat, prob)],
    }


def predict_day(cfg: dict, version_dir: str, date: pd.Timestamp) -> pd.DataFrame:
    """Calibrated probability for every forest cell in the table on `date`."""
    mcfg, tb = cfg["model"], cfg["table"]
    feats = feature_list(mcfg)
    season = int(season_of(pd.DatetimeIndex([date]), tb["season_end_month"])[0])
    path = os.path.join(cfg["output_dir"], "table", f"{season}.parquet")
    if not os.path.exists(path):
        raise FileNotFoundError(f"no table for season {season}: {path}")
    df = pd.read_parquet(path, columns=["cell_id", "date"] + feats)
    df = df[df["date"] == date]
    if df.empty:
        raise ValueError(f"no rows for {date.date()} in the {season} table")
    booster = lgb.Booster(model_file=os.path.join(version_dir, "lightgbm.txt"))
    raw = booster.predict(df[feats])
    cal = joblib.load(os.path.join(version_dir, "calibrators.joblib"))["lightgbm"]
    return pd.DataFrame({"cell_id": df["cell_id"].to_numpy(), "probability": cal.predict(raw)})


def build(cfg: dict, version_dir: str, date: str, live: bool = False) -> dict:
    base = cfg["output_dir"]
    ts = pd.Timestamp(date)
    scored = predict_day(cfg, version_dir, ts)
    grid = pd.read_parquet(os.path.join(base, "grid.parquet"), columns=["cell_id", "x", "y"]).set_index("cell_id")
    dist = pd.read_parquet(os.path.join(base, "districts.parquet"), columns=["cell_id", "district"]).set_index("cell_id")["district"]
    g = grid.loc[scored["cell_id"]]
    sq = cell_squares(g["x"].to_numpy(), g["y"].to_numpy(), 0.0, cfg["grid"]["crs"])   # size 0 = the cell centre
    districts = sorted(dist.unique())
    di = {n: i for i, n in enumerate(districts)}
    doc = risk_document(scored["cell_id"], sq[:, 0, 0], sq[:, 0, 1], scored["probability"],
                        [di[dist[c]] for c in scored["cell_id"]], districts, ts.date(), os.path.basename(version_dir.rstrip("/\\")), live)
    out_dir = cfg["web"]["output_dir"]
    os.makedirs(out_dir, exist_ok=True)
    write_json(out_dir, "risk.json", doc)
    return {"date": doc["date"], "cells": len(doc["cells"]), "max_probability": float(scored["probability"].max()), "live": live}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--live"]
    if len(args) != 3:
        sys.exit("usage: python -m integration.publish_risk config/uttarakhand.yaml <models/vYYYYMMDD-HHMM> YYYY-MM-DD [--live]")
    print(build(load_config(args[0]), args[1], args[2], live="--live" in sys.argv))
