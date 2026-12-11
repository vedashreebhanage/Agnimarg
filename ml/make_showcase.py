"""Showcase numbers and charts for the website, decks and reviewers (docs/showcase/).

Measures only. It loads the already-trained models, calibrators and baselines from each run's
folder and re-scores the test seasons. It fits nothing, changes no setting and chooses nothing.

  published  v20261205-1959  (the model the product ships)
  candidate  v20261211-0945  (fine-tuning result; docs/MODEL.md section 9: not a clear win)

Every point score is checked against the metrics.csv that ml/train.py wrote for the same run and
against numbers quoted in docs/MODEL.md; differences are listed under "Discrepancies".
95% ranges resample whole days with seed 20261116 and the number of draws each run used, so they
reproduce that run's reported PR-AUC ranges.

Usage:
    python -m ml.make_showcase config/uttarakhand.yaml            # regenerate docs/showcase/
    python -m ml.make_showcase config/uttarakhand.yaml --check    # recompute; fail if any committed number differs
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sys
import time
from datetime import datetime

import joblib
import lightgbm as lgb
import matplotlib
import numpy as np
import pandas as pd
import sklearn
import yaml

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402


def _plain(v, _pos=None):
    return f"{v:.4f}".rstrip("0").rstrip(".") if v < 1 else f"{v:g}"

from imagery.grid import load_config  # noqa: E402
from ml import metrics as M  # noqa: E402
from ml.baselines import heuristic_score, persistence_score  # noqa: E402
from ml.train import RECENT, guard, roles  # noqa: E402

RUNS = {"published": "v20261205-1959", "candidate": "v20261211-0945"}
OUT = os.path.join("docs", "showcase")
SCOPES = ["all_seasons", "2024", "2025", "2026", "new_fires_only"]
TRAIN_SCOPE = {"all_seasons": "all test", "2024": "2024", "2025": "2025", "2026": "2026",
               "new_fires_only": "all test new fires", "2024_new_fires": "2024 new fires",
               "2025_new_fires": "2025 new fires", "2026_new_fires": "2026 new fires"}
CMP_SCOPES = ["all_seasons", "2024", "2025", "2026", "new_fires_only", "2024_new_fires", "2025_new_fires", "2026_new_fires"]
BASELINES = ["climatology", "heuristic", "persistence", "logistic"]
NAMES = ["published", "candidate"] + BASELINES
LABEL = {"published": "LightGBM v20261205-1959 (published)", "candidate": "LightGBM v20261211-0945 (candidate)",
         "climatology": "Climatology (cell's past fire rate for the month)",
         "heuristic": "Prototype heuristic (heat, dryness and wind)",
         "persistence": "Persistence rule (recent nearby fires, then fire history)",
         "logistic": "Logistic regression"}
SHORT = {"published": "LightGBM published", "candidate": "LightGBM candidate", "climatology": "Climatology",
         "heuristic": "Prototype heuristic", "persistence": "Persistence rule", "logistic": "Logistic regression"}
COMPARE_REPS = 100          # ml/compare_models.py default, used for docs/MODEL.md section 9

LIMITS = [
    "Labels are satellite fire detections (VIIRS): small, short or cloud-hidden fires are missed, so every "
    "score measures fires the satellite saw.",
    "Training used ERA5-Land reanalysis weather on cells of about 9 km; live use will have forecast weather, "
    "which has not yet been backtested, so live skill is expected to be somewhat lower.",
    "Probabilities can be off by up to about 2x over a whole season, because the fire rate swings between years.",
    "The forecast ranks patrol priority; it does not promise where fire will or will not happen. Most fires "
    "fall outside the day's top 5% of cells.",
    "95% ranges come from resampling whole days with replacement (fires on the same day are linked).",
]
FOOTNOTE = ("Limits: labels are satellite detections (small or cloud-hidden fires missed). Trained on ~9 km ERA5 "
            "weather; live use has forecast weather (not yet backtested).\nProbabilities can be off by up to ~2x in "
            "a season. Ranks patrol priority; not a promise of where fire will or will not happen. "
            "95% ranges: whole-day resampling.")

FEATURE_LABELS = {
    "fire_days_season_so_far": "Fire days in this cell so far this season",
    "nbr_fire_recent": "Fires within about 2 km in the last 7 days",
    "fire_days_last_season": "Fire days in this cell last season",
    "fire_rate_prior_seasons": "Cell's fire rate in earlier seasons",
    "doy": "Day of year",
    "frac_tree": "Tree cover share", "frac_shrub": "Shrub cover share", "frac_grass": "Grass cover share",
    "frac_crop": "Cropland share", "frac_built": "Built-up share",
    "elev_mean_m": "Elevation", "elev_std_m": "Ruggedness (spread of elevation)",
    "slope_mean_deg": "Slope", "northness": "Faces north", "eastness": "Faces east",
    "population": "Population", "dist_road_m": "Distance to road", "dist_path_m": "Distance to path",
    "dist_settlement_m": "Distance to settlement",
    "tmax_c": "Highest temperature of the day", "tmin_c": "Lowest temperature of the day",
    "rh_min_pct": "Lowest relative humidity of the day", "vpd_max_kpa": "Peak air dryness (VPD)",
    "wind_max_ms": "Strongest wind of the day", "wind_mean_ms": "Mean wind of the day",
    "precip_mm": "Rain that day", "soil_moist": "Soil moisture", "rain_7d_mm": "Rain in the previous 7 days",
    "rain_30d_mm": "Rain in the previous 30 days", "rain_90d_mm": "Rain in the previous 90 days",
    "days_since_rain": "Days since rain", "tmax_7d_c": "Mean high temperature, previous 7 days",
    "vpd_7d_kpa": "Mean air dryness, previous 7 days",
    "rain_180d_mm": "Rain in the previous 180 days", "rain_365d_mm": "Rain in the previous 365 days",
    "rain_90d_ratio": "90-day rain compared with normal for the month",
    "kbdi_mm": "Soil dryness index (KBDI)",
    "tpi_5km_m": "Height above surroundings (5 km)", "tpi_11km_m": "Height above surroundings (11 km)",
    "fuel_cont_5km": "Tree and shrub cover within 5 km",
}

# Numbers quoted in docs/MODEL.md: (section, what, model, scope, metric, quoted value, decimals shown)
QUOTED = [
    ("8", "LightGBM PR-AUC", "published", "all_seasons", "pr_auc", 0.028, 3),
    ("8", "LightGBM PR-AUC range, low", "published", "all_seasons", "pr_auc_lo", 0.023, 3),
    ("8", "LightGBM PR-AUC range, high", "published", "all_seasons", "pr_auc_hi", 0.033, 3),
    ("8", "LightGBM top 1%", "published", "all_seasons", "capture_top_1pct", 0.10, 2),
    ("8", "LightGBM top 5%", "published", "all_seasons", "capture_top_5pct", 0.30, 2),
    ("8", "LightGBM best cost-loss value", "published", "all_seasons", "best_cost_loss_value", 0.59, 2),
    ("8", "LightGBM top 5%, 2024", "published", "2024", "capture_top_5pct", 0.29, 2),
    ("8", "LightGBM top 5%, 2025", "published", "2025", "capture_top_5pct", 0.37, 2),
    ("8", "LightGBM top 5%, 2026", "published", "2026", "capture_top_5pct", 0.30, 2),
    ("8", "Climatology PR-AUC", "climatology", "all_seasons", "pr_auc", 0.004, 3),
    ("8", "Climatology top 1%", "climatology", "all_seasons", "capture_top_1pct", 0.03, 2),
    ("8", "Climatology top 5%", "climatology", "all_seasons", "capture_top_5pct", 0.14, 2),
    ("8", "Climatology best cost-loss value", "climatology", "all_seasons", "best_cost_loss_value", 0.15, 2),
    ("8", "Heuristic PR-AUC", "heuristic", "all_seasons", "pr_auc", 0.004, 3),
    ("8", "Heuristic top 1%", "heuristic", "all_seasons", "capture_top_1pct", 0.01, 2),
    ("8", "Heuristic top 5%", "heuristic", "all_seasons", "capture_top_5pct", 0.04, 2),
    ("8", "Heuristic best cost-loss value", "heuristic", "all_seasons", "best_cost_loss_value", 0.33, 2),
    ("8", "Logistic PR-AUC", "logistic", "all_seasons", "pr_auc", 0.019, 3),
    ("8", "Logistic top 1%", "logistic", "all_seasons", "capture_top_1pct", 0.07, 2),
    ("8", "Logistic top 5%", "logistic", "all_seasons", "capture_top_5pct", 0.22, 2),
    ("8", "Logistic best cost-loss value", "logistic", "all_seasons", "best_cost_loss_value", 0.51, 2),
    ("8", "Highest probability given (published)", "published", "all_seasons", "highest_probability_given", 0.107, 3),
    ("9", "Persistence PR-AUC", "persistence", "all_seasons", "pr_auc", 0.016, 3),
    ("9", "Persistence top 1%", "persistence", "all_seasons", "capture_top_1pct", 0.091, 3),
    ("9", "Persistence top 5%", "persistence", "all_seasons", "capture_top_5pct", 0.279, 3),
    ("9", "Persistence new-fire PR-AUC", "persistence", "new_fires_only", "pr_auc", 0.0010, 4),
    ("9", "Persistence new-fire top 5%", "persistence", "new_fires_only", "capture_top_5pct", 0.126, 3),
    ("9", "Logistic PR-AUC (section 9 table)", "logistic", "all_seasons", "pr_auc", 0.018, 3),
    ("9", "Logistic top 5% (section 9 table)", "logistic", "all_seasons", "capture_top_5pct", 0.208, 3),
    ("9", "Candidate PR-AUC", "candidate", "all_seasons", "pr_auc", 0.0282, 4),
    ("9", "Candidate PR-AUC range, low", "candidate", "all_seasons", "pr_auc_lo", 0.0232, 4),
    ("9", "Candidate PR-AUC range, high", "candidate", "all_seasons", "pr_auc_hi", 0.0340, 4),
    ("9", "Candidate top 1%", "candidate", "all_seasons", "capture_top_1pct", 0.106, 3),
    ("9", "Candidate top 5%", "candidate", "all_seasons", "capture_top_5pct", 0.305, 3),
    ("9", "Candidate new-fire PR-AUC", "candidate", "new_fires_only", "pr_auc", 0.0035, 4),
    ("9", "Candidate new-fire top 5%", "candidate", "new_fires_only", "capture_top_5pct", 0.205, 3),
    ("9", "Candidate highest probability given", "candidate", "all_seasons", "highest_probability_given", 0.15, 2),
    ("9", "Published new-fire PR-AUC", "published", "new_fires_only", "pr_auc", 0.0036, 4),
    ("9", "Published new-fire top 5%", "published", "new_fires_only", "capture_top_5pct", 0.197, 3),
]

# Written after looking at each difference; keyed by the discrepancy's "what".
EXPLAIN: dict[str, str] = {
    "Logistic PR-AUC (section 9 table)":
        "Two different logistic models. The section 9 table quotes the logistic regression refitted in the candidate "
        "run (v20261211-0945, 40 features, PR-AUC 0.0178). This card uses the one from the published run "
        "(v20261205-1959, 33 features), as section 8 does (quoted there as 0.019, which matches).",
    "Fire on about 1 in 770 forest cell-days":
        "The weighted test fire rate is 0.00136 (1 in 733). Section 8 gives the chance PR-AUC as 'about 0.0013', "
        "and 1 / 0.0013 = 769, so the 770 most likely came from that rounded rate. [mine: not confirmed]",
    "Logistic top 5% (section 9 table)":
        "Same cause: section 9 quotes the candidate run's logistic regression (20.8%); this card uses the published "
        "run's (21.6%; section 8 quotes 22%, which matches).",
}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ day-resampled ranges

def ap_prepare(y, p, w):
    """Sort once by score; a day resample changes weights, never the order."""
    idx = np.flatnonzero(w > 0)
    o = idx[np.argsort(-p[idx], kind="mergesort")]
    ps = p[o]
    return o, np.r_[ps[1:] != ps[:-1], True]


def ap_weighted(y, w, o, last):
    """Equal to sklearn's average_precision_score with sample weights (tied scores grouped)."""
    tp = np.cumsum((y[o] * w[o]).astype(np.float64))[last]
    fp = np.cumsum(((1 - y[o]) * w[o]).astype(np.float64))[last]
    if tp[-1] <= 0:
        return float("nan")
    return float(np.sum(np.diff(np.r_[0.0, tp / tp[-1]]) * tp / (tp + fp)))


def day_draws(day, reps, seed):
    """Day multipliers, the same draws as ml.metrics.bootstrap_days."""
    uniq, inv = np.unique(day, return_inverse=True)
    rng = np.random.default_rng(seed)
    for _ in range(reps):
        yield uniq, inv, np.bincount(rng.integers(0, len(uniq), len(uniq)), minlength=len(uniq))


def pr_auc_range(y, w, day, p, reps, seed):
    o, _ = ap_prepare(y, p, w)
    out = []
    for _, inv, cnt in day_draws(day, reps, seed):
        ww = w * cnt[inv]
        oo = o[(ww > 0)[o]]
        ps = p[oo]
        out.append(ap_weighted(y, ww, oo, np.r_[ps[1:] != ps[:-1], True]))
    return float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))


def capture_parts(y, p, day, w, share):
    """Per day: weighted fires in the day's top `share` of cells, and all weighted fires. Resampling
    multiplies a whole day's weights by one number, which keeps that day's top set unchanged."""
    df = pd.DataFrame({"y": np.asarray(y, np.float64), "p": p, "d": day, "w": w})
    df = df.sort_values(["d", "p"], ascending=[True, False], kind="stable")
    cw = df.groupby("d")["w"].cumsum()
    tot = df.groupby("d")["w"].transform("sum")
    df["inside"] = ((cw - df["w"]) < share * tot) * df["y"] * df["w"]
    df["fw"] = df["y"] * df["w"]
    g = df.groupby("d")[["inside", "fw"]].sum()
    return g.index.to_numpy(), g["inside"].to_numpy(), g["fw"].to_numpy()


def capture_with_range(y, w, day, p, share, reps, seed):
    d, ins, fw = capture_parts(y, p, day, w, share)
    est = float(ins.sum() / fw.sum())
    vals = []
    for uniq, _, cnt in day_draws(day, reps, seed):
        m = pd.Series(cnt.astype(np.float64), index=uniq).reindex(d).to_numpy()
        vals.append((m * ins).sum() / (m * fw).sum())
    return est, float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def compare_fast(y, w, day, pa, pb, reps, seed):
    """Same output as ml.compare_models.compare_block (same draws), with the fast PR-AUC."""
    row = {"fire_rows": int(y.sum()), "pr_auc_a": M.average_precision(y, pa, w), "pr_auc_b": M.average_precision(y, pb, w)}
    parts = {}
    for share in (0.01, 0.05):
        for k, p in (("a", pa), ("b", pb)):
            parts[(share, k)] = capture_parts(y, p, day, w, share)
            row[f"top_{share}_{k}"] = parts[(share, k)][1].sum() / parts[(share, k)][2].sum()
    prep = {k: ap_prepare(y, p, w)[0] for k, p in (("a", pa), ("b", pb))}
    gaps = {"pr_auc": [], "top_0.01": [], "top_0.05": []}
    for uniq, inv, cnt in day_draws(day, reps, seed):
        ww = w * cnt[inv]
        ap = {}
        for k, p in (("a", pa), ("b", pb)):
            oo = prep[k][(ww > 0)[prep[k]]]
            ps = p[oo]
            ap[k] = ap_weighted(y, ww, oo, np.r_[ps[1:] != ps[:-1], True])
        gaps["pr_auc"].append(ap["b"] - ap["a"])
        mday = pd.Series(cnt.astype(np.float64), index=uniq)
        for share in (0.01, 0.05):
            cap = {}
            for k in ("a", "b"):
                d, ins, fw = parts[(share, k)]
                md = mday.reindex(d).to_numpy()
                cap[k] = (md * ins).sum() / (md * fw).sum()
            gaps[f"top_{share}"].append(cap["b"] - cap["a"])
    for g, v in gaps.items():
        row[f"{g}_gap_lo"], row[f"{g}_gap_hi"] = float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))
    return row


def bins_with_counts(y, p, w, bins):
    """M.reliability_table plus the number of table rows in each bin."""
    t = M.reliability_table(y, p, w, bins)
    order = np.argsort(np.asarray(p, np.float64), kind="stable")
    ws = np.asarray(w, np.float64)[order]
    cw = np.cumsum(ws)
    b = np.minimum((cw - ws / 2) / cw[-1] * bins, bins - 1).astype(int)
    t["rows"] = [int((b == k).sum()) for k in t["bin"]]
    return t


# ------------------------------------------------------------------ scoring

def score_scope(y, w, day, raw, cal, mcfg, reps, seed):
    base = float(np.average(y, weights=w))
    r = {"rows": int(len(y)), "fire_rows": int(y.sum()), "fire_rate": base, "fire_rate_one_in": 1.0 / base,
         "pr_auc": M.average_precision(y, raw, w)}
    r["pr_auc_lo"], r["pr_auc_hi"] = pr_auc_range(y, w, day, raw, reps, seed)
    r["lift_over_chance"], r["lift_lo"], r["lift_hi"] = r["pr_auc"] / base, r["pr_auc_lo"] / base, r["pr_auc_hi"] / base
    for share, key in ((0.01, "capture_top_1pct"), (0.05, "capture_top_5pct")):
        r[key], r[key + "_lo"], r[key + "_hi"] = capture_with_range(y, w, day, raw, share, reps, seed)
    r["brier"] = M.brier(y, cal, w)
    r["ece"] = M.ece(y, cal, w, mcfg["ece_bins"])
    curve = {f"{a:g}": M.relative_value(y, cal, a, w) for a in mcfg["cost_loss_ratios"]}
    best = max(curve, key=curve.get)
    r["best_cost_loss_value"], r["best_cost_loss_ratio"] = curve[best], float(best)
    r["cost_loss_curve"] = curve
    r["highest_probability_given"] = float(np.max(cal))
    r["bootstrap_reps"] = reps
    return r


def compute(cfg: dict, say=print) -> dict:
    out_dir, mcfg, seed = cfg["output_dir"], cfg["model"], int(cfg["seed"])
    mdir, table_dir = os.path.join(out_dir, "models"), os.path.join(out_dir, "table")
    meta = {k: yaml.safe_load(open(os.path.join(mdir, v, "metadata.yaml"), encoding="utf-8")) for k, v in RUNS.items()}
    seasons = sorted(int(f[:-8]) for f in os.listdir(table_dir) if f.endswith(".parquet"))
    R = roles(seasons, cfg["table"]["splits"], mcfg)
    for k in RUNS:
        if meta[k]["roles"] != R:
            raise ValueError(f"{RUNS[k]} used roles {meta[k]['roles']}, the table now gives {R}")
    test = R["test"]
    reps = {k: int(meta[k]["model_config"]["bootstrap_reps"]) for k in RUNS}
    booster = {k: lgb.Booster(model_file=os.path.join(mdir, v, "lightgbm.txt")) for k, v in RUNS.items()}
    calib = {k: joblib.load(os.path.join(mdir, v, "calibrators.joblib")) for k, v in RUNS.items()}
    base_models = joblib.load(os.path.join(mdir, RUNS["published"], "baselines.joblib"))
    logit_feats = list(base_models["logistic"].feature_names_in_)
    # Persistence was added after the published run, so its calibrator (isotonic on 2023) comes from
    # the candidate run. The persistence score itself is the same in both runs.
    cal_of = {"published": calib["published"]["lightgbm"], "candidate": calib["candidate"]["lightgbm"],
              "climatology": calib["published"]["climatology"], "heuristic": calib["published"]["heuristic"],
              "logistic": calib["published"]["logistic"], "persistence": calib["candidate"]["persistence"]}
    reps_of = {"published": reps["published"], "candidate": reps["candidate"], **{b: reps["published"] for b in BASELINES}}

    splits = []
    for s in seasons:
        t = pd.read_parquet(os.path.join(table_dir, f"{s}.parquet"), columns=["fire", "weight"])
        role = ("train" if s in R["fit"] else "calibration" if s in R["calibrate"] else
                "test" if s in test else "not used")
        splits.append({"season": s, "role": role, "rows": int(len(t)), "fire_rows": int(t["fire"].sum()),
                       "cell_days_represented": float(t["weight"].sum()),
                       "fire_rate": float(np.average(t["fire"], weights=t["weight"]))})
    say("split sizes read")

    feats = {k: list(meta[k]["features"]) for k in RUNS}
    cols = sorted({"season", "date", "cell_id", "fire", "weight", RECENT, "fire_rate_prior_seasons", "tmax_c",
                   "rh_min_pct", "wind_max_ms"} | set(feats["published"]) | set(feats["candidate"]))
    pool = {k: [] for k in ("y", "w", "day", "new", "season")}
    raw = {n: [] for n in NAMES}
    for s in test:
        te = guard(pd.read_parquet(os.path.join(table_dir, f"{s}.parquet"), columns=cols), test, "showcase")
        raw["published"].append(booster["published"].predict(te[feats["published"]]))
        raw["candidate"].append(booster["candidate"].predict(te[feats["candidate"]]))
        raw["climatology"].append(base_models["climatology"].predict(te["cell_id"].to_numpy(), te["date"].dt.month.to_numpy()))
        raw["heuristic"].append(np.asarray(heuristic_score(te["tmax_c"], te["rh_min_pct"], te["wind_max_ms"]), np.float64))
        raw["persistence"].append(persistence_score(te))
        raw["logistic"].append(base_models["logistic"].predict_proba(te[logit_feats])[:, 1])
        pool["y"].append(te["fire"].to_numpy(np.int8)); pool["w"].append(te["weight"].to_numpy(np.float64))
        pool["day"].append(te["date"].to_numpy()); pool["new"].append(te[RECENT].to_numpy() == 0)
        pool["season"].append(np.full(len(te), s, np.int16))
        say(f"scored season {s}")
        del te
    y, w, day, new, sea = (np.concatenate(pool[k]) for k in ("y", "w", "day", "new", "season"))
    raw = {n: np.concatenate(v) for n, v in raw.items()}
    cal = {n: np.asarray(cal_of[n].predict(raw[n]), np.float64) for n in NAMES}
    masks = {"all_seasons": np.ones(len(y), bool), "new_fires_only": new, **{str(s): sea == s for s in test}}

    res = {n: {} for n in NAMES}
    for sc in SCOPES:
        m = masks[sc]
        for n in NAMES:
            res[n][sc] = score_scope(y[m], w[m], day[m], raw[n][m], cal[n][m], mcfg, reps_of[n], seed)
        say(f"scope {sc} done")

    # published vs candidate, same day draws (as ml/compare_models.py)
    cmp_rows = []
    cmp_masks = {**masks, **{f"{s}_new_fires": (sea == s) & new for s in test}}
    for sc in CMP_SCOPES:
        m = cmp_masks[sc]
        cmp_rows.append({"scope": sc, **compare_fast(y[m], w[m], day[m], raw["published"][m], raw["candidate"][m],
                                                      COMPARE_REPS, seed)})
    say("published vs candidate comparison done")

    bins = {n: bins_with_counts(y, cal[n], w, mcfg["ece_bins"]) for n in NAMES}

    # ---- checks
    disc, checked = [], 0
    trained = {k: pd.read_csv(os.path.join(mdir, v, "metrics.csv")) for k, v in RUNS.items()}
    source = {"published": ("published", "lightgbm"), "candidate": ("candidate", "lightgbm"),
              "climatology": ("published", "climatology"), "heuristic": ("published", "heuristic"),
              "logistic": ("published", "logistic"), "persistence": ("candidate", "persistence")}
    cols_chk = {"pr_auc": "pr_auc", "brier": "brier", "ece": "ece", "capture_top_1pct": "capture_top_0.01",
                "capture_top_5pct": "capture_top_0.05", "pr_auc_lo": "pr_auc_lo", "pr_auc_hi": "pr_auc_hi"}
    for n in NAMES:
        run_key, model = source[n]
        t = trained[run_key]
        for sc in SCOPES:
            row = t[(t["season"] == TRAIN_SCOPE[sc]) & (t["model"] == model)]
            if row.empty:
                continue
            row = row.iloc[0]
            for mine, theirs in cols_chk.items():
                b = row.get(theirs)
                if b is None or pd.isna(b):
                    continue
                if n == "persistence" and mine in ("pr_auc_lo", "pr_auc_hi"):
                    continue      # candidate run drew 100 times; baselines here use the published run's 200
                checked += 1
                a = res[n][sc][mine]
                if not np.isclose(a, b, rtol=1e-6, atol=1e-12):
                    disc.append({"what": f"{n}, {sc}, {mine}", "this_script": a, "other": float(b),
                                 "other_source": f"{RUNS[run_key]}/metrics.csv (ml/train.py)"})
    cmp_path = os.path.join(mdir, f"compare_{RUNS['published']}_vs_{RUNS['candidate']}.csv")
    if os.path.exists(cmp_path):
        old = pd.read_csv(cmp_path).set_index("season")
        for r in cmp_rows:
            key = TRAIN_SCOPE[r["scope"]]
            if key not in old.index:
                continue
            for c in old.columns:
                if c in r and not pd.isna(old.loc[key, c]):
                    checked += 1
                    if not np.isclose(r[c], old.loc[key, c], rtol=1e-6, atol=1e-12):
                        disc.append({"what": f"comparison, {r['scope']}, {c}", "this_script": r[c],
                                     "other": float(old.loc[key, c]), "other_source": os.path.basename(cmp_path)})
    quotes = []
    for sec, what, n, sc, metric, q, dec in QUOTED:
        val = res[n][sc][metric]
        ok = abs(val - q) <= 0.5 * 10 ** (-dec) + 1e-12
        quotes.append({"section": sec, "what": what, "quoted": q, "computed": val, "matches": bool(ok)})
        if not ok:
            disc.append({"what": what, "this_script": val, "other": q, "other_source": f"docs/MODEL.md section {sec}"})
    one_in = 1.0 / res["published"]["all_seasons"]["fire_rate"]
    quotes.append({"section": "8", "what": "Fire on about 1 in 770 forest cell-days", "quoted": 770,
                   "computed": one_in, "matches": bool(abs(one_in - 770) / 770 < 0.01)})
    if not quotes[-1]["matches"]:
        disc.append({"what": quotes[-1]["what"], "this_script": one_in, "other": 770,
                     "other_source": "docs/MODEL.md section 8"})
    for d in disc:
        d["explanation"] = EXPLAIN.get(d["what"])

    table_now = {f"{s}.parquet": sha256(os.path.join(table_dir, f"{s}.parquet")) for s in test}
    fp_notes = []
    for k in RUNS:
        for f, h in table_now.items():
            then = meta[k]["inputs_sha256"].get(f"data/processed/uttarakhand/table/{f}")
            clean_run = not any(d["other_source"].startswith(RUNS[k]) for d in disc)
            if then and then != h:
                fp_notes.append(f"{RUNS[k]} was scored on table/{f} with SHA-256 {then[:12]}...; the file is now "
                                f"{h[:12]}... (the table was rebuilt on 2026-12-11 to add the candidate's new "
                                "columns" + ("; this run's re-scored numbers still match its metrics.csv)" if clean_run else
                                             "; see Discrepancies)"))

    region, rt_path = None, os.path.join(mdir, RUNS["published"], "region_test.csv")
    if os.path.exists(rt_path):
        region = []
        for _, r in pd.read_csv(rt_path).iterrows():
            region.append({"model_version": RUNS["published"], "tested_on": r["tested_on"], "model": r["model"],
                           "test_rows": int(r["test_rows"]), "fire_rows": int(r["fire_rows"]),
                           "pr_auc": float(r["pr_auc"]), "pr_auc_lo": None, "pr_auc_hi": None,
                           "capture_top_1pct": float(r["capture_top_0.01"]),
                           "capture_top_5pct": float(r["capture_top_0.05"]),
                           "brier": float(r["brier"]), "ece": float(r["ece"])})

    fi = []
    for k in RUNS:
        g = booster[k].feature_importance("gain")
        df = pd.DataFrame({"feature": booster[k].feature_name(), "gain": g}).sort_values("gain", ascending=False)
        tot = df["gain"].sum()
        for i, r in enumerate(df.head(15).itertuples()):
            fi.append({"model_version": RUNS[k], "status": k, "rank": i + 1, "feature": r.feature,
                       "label": FEATURE_LABELS.get(r.feature, r.feature), "gain": float(r.gain),
                       "share_of_total_gain": float(r.gain / tot), "new_in_candidate": r.feature not in feats["published"]})

    def settings(k):
        s = meta[k]["lightgbm_settings"]
        return {"leaves": s["num_leaves"], "min_rows_per_leaf": s["min_child_samples"], "trees": s["n_estimators"],
                "learning_rate": s["learning_rate"], "row_sampling": s.get("subsample", 1.0),
                "feature_sampling": s.get("colsample_bytree", 1.0)}

    ccfg = meta["candidate"].get("lightgbm_calibration", {})
    models = [
        {"version": RUNS["published"], "status": "published", "trained_on": R["fit"], "calibrated_on": R["calibrate"],
         "calibration_method": "isotonic regression", "n_features": len(feats["published"]),
         "settings": settings("published"), "settings_source": "grid search, trained 2018-2021, checked on 2022"},
        {"version": RUNS["candidate"], "status": "candidate", "trained_on": R["fit"],
         "calibrated_on": [int(x) for x in ccfg.get("lightgbm_seasons", [])],
         "calibration_method": f"{ccfg.get('method')} calibration on out-of-sample scores (rolling origin)",
         "n_features": len(feats["candidate"]), "settings": settings("candidate"),
         "settings_source": meta["candidate"]["model_config"].get("chosen", {}).get("source"),
         "shipping_verdict": "Not a clear win over the published model (docs/MODEL.md section 9); kept for comparison."},
    ]

    def flat(n):
        src = RUNS.get(n) or ("rule, no fitted model" if n in ("heuristic", "persistence") else
                               f"fitted in the {RUNS['published']} run")
        return [{"model": SHORT[n], "key": n, "model_version": RUNS.get(n), "source": src, "scope": sc, **{k: v for k, v in res[n][sc].items() if k != "cost_loss_curve"}} for sc in SCOPES]

    test_splits = [s for s in splits if s["role"] == "test"]
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "generated_by": "python -m ml.make_showcase config/uttarakhand.yaml",
        "region": "uttarakhand",
        "seed": seed,
        "data_manifest_sha256": sha256(os.path.join("data", "manifest.csv")),
        "test_table_sha256": table_now,
        "library_versions": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                             "scikit-learn": sklearn.__version__, "lightgbm": lgb.__version__,
                             "matplotlib": matplotlib.__version__},
        "library_versions_at_training": {RUNS[k]: meta[k]["libraries"] for k in RUNS},
        "run_options": {
            "mode": "re-score saved models on the test seasons; nothing fitted, tuned or chosen",
            "test_seasons": test, "scopes": SCOPES,
            "new_fires_only": "rows with no fire within about 2 km in the previous 7 days (nbr_fire_recent == 0)",
            "bootstrap_reps": {RUNS["published"]: reps["published"], RUNS["candidate"]: reps["candidate"],
                               "baselines": reps["published"], "published_vs_candidate_gap": COMPARE_REPS},
            "bootstrap": "whole days drawn with replacement, numpy default_rng(seed); same draws as ml/train.py",
            "ranking_scores": "raw model scores (PR-AUC, capture)",
            "probability_scores": "each run's saved calibrator (Brier, ECE, cost-loss, calibration bins)",
            "baselines_from": f"{RUNS['published']}; the persistence rule's calibrator from {RUNS['candidate']}, "
                              "because persistence was added after the published run",
            "cost_loss_ratios": mcfg["cost_loss_ratios"], "ece_bins": mcfg["ece_bins"],
            "training_run_options": {RUNS[k]: meta[k].get("run_options", "full run: all models and the region test")
                                     for k in RUNS},
        },
        "models": models,
        "splits": {"seasons": splits, "train": R["fit"], "calibration": R["calibrate"], "test": test,
                   "sampling": "all fire rows kept; no-fire rows sampled (2% for training seasons, 10% for "
                               "calibration and test), each kept row weighted by 1 / rate",
                   "test_rows": sum(s["rows"] for s in test_splits),
                   "test_fire_rows": sum(s["fire_rows"] for s in test_splits),
                   "test_base_fire_rate": res["published"]["all_seasons"]["fire_rate"],
                   "test_base_fire_rate_one_in": one_in},
        "test_metrics": flat("published") + flat("candidate"),
        "baselines": [r for b in BASELINES for r in flat(b)],
        "cost_loss_curves": [{"model": SHORT[n], "key": n, "scope": "all_seasons", "cost_loss_ratio": float(a), "value": v}
                             for n in NAMES for a, v in res[n]["all_seasons"]["cost_loss_curve"].items()],
        "published_vs_candidate": [{**r, "note": "a = published, b = candidate; gap = b - a, same day draws"} for r in cmp_rows],
        "region_test": region,
        "region_test_candidate": None,
        "region_test_candidate_reason": "not run: the candidate's final run skipped the region test to fit in "
                                        "30 minutes (docs/MODEL.md section 9). Re-running it means fitting new "
                                        "division models, which this script does not do.",
        "calibration_bins": [{"model": SHORT[n], "key": n, "bin": int(r.bin), "mean_predicted": float(r.mean_predicted),
                              "observed_rate": float(r.observed_rate), "rows": int(r.rows),
                              "cell_days_represented": float(r.weight), "p_min": float(r.p_min), "p_max": float(r.p_max)}
                             for n in NAMES for r in bins[n].itertuples()],
        "feature_importance": fi,
        "highest_probability_given": [{"model": SHORT[n], "key": n, "value": res[n]["all_seasons"]["highest_probability_given"]}
                                      for n in NAMES],
        "limits": LIMITS,
        "not_measured": [
            {"item": "Region test for the candidate model", "value": None,
             "reason": "its final run skipped the region test; this script fits no models"},
            {"item": "95% ranges for the region test", "value": None, "reason": "ml/train.py does not compute them"},
            {"item": "Persistence and logistic baselines in the region test", "value": None,
             "reason": "the region test scored only LightGBM, climatology and the heuristic"},
            {"item": "XGBoost and 'LightGBM with location' cross-checks for the candidate", "value": None,
             "reason": "skipped in its final run; the published model's are in docs/MODEL.md section 8"},
            {"item": "Skill with forecast weather instead of ERA5", "value": None,
             "reason": "no archived forecast has been downloaded (open decision 2 in CLAUDE.md)"},
            {"item": "95% ranges for Brier score, ECE and cost-loss value", "value": None,
             "reason": "only PR-AUC and capture ranges are computed"},
            {"item": "Model version of the website sample data", "value": None,
             "reason": "data/sample/uttarakhand is synthetic (scripts/make_sample_web_data.py), not a model output"},
        ],
        "checks": {"values_checked_against_run_outputs": checked, "model_md_quotes": quotes,
                   "table_fingerprint_notes": fp_notes},
        "discrepancies": disc,
    }


# ------------------------------------------------------------------ CSV tables

def write_csvs(card, out):
    head = "".join(f"# {x}\n" for x in ["Agnimarg showcase table; see model_card.json and SHOWCASE.md"] + LIMITS)
    tables = {
        "models": [{**{k: v for k, v in m.items() if k != "settings"}, **m["settings"]} for m in card["models"]],
        "splits": card["splits"]["seasons"],
        "test_metrics": card["test_metrics"], "baselines": card["baselines"],
        "cost_loss_curves": card["cost_loss_curves"], "published_vs_candidate": card["published_vs_candidate"],
        "region_test": card["region_test"] or [], "calibration_bins": card["calibration_bins"],
        "feature_importance": card["feature_importance"], "highest_probability_given": card["highest_probability_given"],
        "limits": [{"limit": x} for x in card["limits"]], "not_measured": card["not_measured"],
        "model_md_quotes": card["checks"]["model_md_quotes"], "discrepancies": card["discrepancies"],
    }
    for name, rows in tables.items():
        df = pd.DataFrame(rows)
        for c in df.columns:
            if df[c].map(lambda v: isinstance(v, (list, dict))).any():
                df[c] = df[c].map(json.dumps)
        with open(os.path.join(out, f"{name}.csv"), "w", encoding="utf-8", newline="") as f:
            f.write(head)
            df.to_csv(f, index=False)


# ------------------------------------------------------------------ charts

THEMES = {
    "light": {"bg": "#ffffff", "fg": "#1a1a1a", "muted": "#666666", "grid": "#e3e3e3",
              "col": {"published": "#1f5fa8", "candidate": "#d4700f", "climatology": "#8a8a8a",
                      "heuristic": "#b5b5b5", "persistence": "#3f8f5a", "logistic": "#8a5aa8"}},
    "dark": {"bg": "#14171c", "fg": "#ececec", "muted": "#a8a8a8", "grid": "#2c313a",
             "col": {"published": "#6aa8f0", "candidate": "#f5a04a", "climatology": "#9a9a9a",
                     "heuristic": "#6e6e6e", "persistence": "#6cc38a", "logistic": "#bb8fd6"}},
}


def _fig(th, title, caption, h=5.6):
    fig = plt.figure(figsize=(10, h), facecolor=th["bg"])
    fig.text(0.012, 0.975, title, fontsize=15, weight="bold", color=th["fg"], va="top")
    fig.text(0.012, 0.915, "How to read this: " + caption, fontsize=10.5, color=th["muted"], va="top")
    fig.text(0.012, 0.012, FOOTNOTE, fontsize=8.6, color=th["muted"], va="bottom")
    return fig


def _ax(fig, th, rect):
    ax = fig.add_axes(rect, facecolor=th["bg"])
    for s in ax.spines.values():
        s.set_color(th["muted"])
    ax.tick_params(colors=th["fg"], labelsize=10.5)
    ax.xaxis.label.set_color(th["fg"]); ax.yaxis.label.set_color(th["fg"])
    ax.xaxis.label.set_size(11); ax.yaxis.label.set_size(11)
    ax.grid(True, color=th["grid"], lw=0.8); ax.set_axisbelow(True)
    return ax


def _save(fig, out, name, theme):
    for ext in ("png", "svg"):
        fig.savefig(os.path.join(out, f"{name}_{theme}.{ext}"), dpi=80 if ext == "png" else None,
                    facecolor=fig.get_facecolor(), metadata={"Date": None} if ext == "svg" else None)
    plt.close(fig)


def charts(card, out):
    T = {(r["key"], r["scope"]): r for r in card["test_metrics"] + card["baselines"]}
    for theme, th in THEMES.items():
        C = th["col"]
        # 1 reliability
        fig = _fig(th, "Reliability: predicted vs observed chance of fire",
                   "points on the dotted diagonal are well calibrated; above it, the model predicted too low.", h=6.4)
        ax = _ax(fig, th, (0.09, 0.2, 0.55, 0.64))
        lim = 0
        for n in ("published", "candidate"):
            b = [r for r in card["calibration_bins"] if r["key"] == n]
            xs, ys = [r["mean_predicted"] * 100 for r in b], [r["observed_rate"] * 100 for r in b]
            lim = max(lim, *xs, *ys)
            ax.plot(xs, ys, "o-", color=C[n], label=SHORT[n], ms=6, lw=2)
        ax.plot([0.0004, lim * 1.3], [0.0004, lim * 1.3], ls=":", color=th["muted"], lw=1.5, label="Perfect calibration")
        ax.set_xscale("log"); ax.set_yscale("log")
        ax.set_xlim(0.0004, lim * 1.3); ax.set_ylim(0.0004, lim * 1.3)
        ax.xaxis.set_major_formatter(FuncFormatter(_plain)); ax.yaxis.set_major_formatter(FuncFormatter(_plain))
        ax.set_xlabel("Predicted chance of fire per cell-day (%, log scale)")
        ax.set_ylabel("Observed share with fire (%, log scale)")
        ax.legend(fontsize=10.5, facecolor=th["bg"], labelcolor=th["fg"], edgecolor=th["muted"],
                  loc="upper left", bbox_to_anchor=(1.03, 1))
        fig.text(0.67, 0.45, "10 bins, each holding an equal\nshare of test cell-days\n(2024-2026).",
                 fontsize=10.5, color=th["muted"])
        _save(fig, out, "reliability", theme)

        # 2 top-5% capture, all and new fires
        fig = _fig(th, "Patrol list: share of fires in the day's top 5% of forest cells",
                   "longer bars catch more fires; whiskers are 95% ranges. Chance would catch 5%.", h=6.2)
        for j, (sc, ttl) in enumerate((("all_seasons", "All fires"), ("new_fires_only", "New fires (none nearby in 7 days)"))):
            ax = _ax(fig, th, (0.24 + j * 0.39, 0.2, 0.33, 0.62))
            for i, n in enumerate(NAMES):
                r = T[(n, sc)]
                v, lo, hi = (r["capture_top_5pct"] * 100, r["capture_top_5pct_lo"] * 100, r["capture_top_5pct_hi"] * 100)
                ax.barh(i, v, color=C[n], xerr=[[v - lo], [hi - v]], ecolor=th["fg"], capsize=3)
                ax.text(hi + 0.8, i, f"{v:.1f}%", va="center", fontsize=10, color=th["fg"])
            ax.axvline(5, color=th["muted"], ls="--", lw=1)
            ax.set_yticks(range(len(NAMES)), [SHORT[n] for n in NAMES] if j == 0 else [""] * len(NAMES))
            ax.invert_yaxis(); ax.set_xlim(0, 45)
            ax.set_title(ttl, color=th["fg"], fontsize=12)
            ax.set_xlabel("Fires caught (%)")
        _save(fig, out, "capture_top5", theme)

        # 3 PR-AUC vs chance
        fig = _fig(th, "Ranking quality (PR-AUC), test seasons 2024-2026",
                   "further right is better; the dashed line is what random ranking would score.", h=5.6)
        ax = _ax(fig, th, (0.24, 0.2, 0.7, 0.6))
        for i, n in enumerate(NAMES):
            r = T[(n, "all_seasons")]
            ax.errorbar(r["pr_auc"], i, xerr=[[r["pr_auc"] - r["pr_auc_lo"]], [r["pr_auc_hi"] - r["pr_auc"]]],
                        fmt="o", color=C[n], ecolor=C[n], capsize=4, ms=8, lw=2)
            ax.text(r["pr_auc_hi"] + 0.0006, i, f"{r['pr_auc']:.4f}  ({r['lift_over_chance']:.0f}x chance)",
                    va="center", fontsize=10, color=th["fg"])
        base = card["splits"]["test_base_fire_rate"]
        ax.axvline(base, color="#d33", ls="--", lw=1.5)
        ax.text(base, -0.75, f" chance = {base:.4f}", color="#d33", fontsize=10)
        ax.set_yticks(range(len(NAMES)), [SHORT[n] for n in NAMES]); ax.invert_yaxis()
        ax.set_ylim(len(NAMES) - 0.5, -1)
        ax.set_xlim(0, 0.045)
        ax.set_xlabel("PR-AUC (unitless, 0 to 1) with 95% range")
        _save(fig, out, "pr_auc", theme)

        # 4 capture by season
        fig = _fig(th, "Fires in the day's top 5% of cells, by season",
                   "each group is one fire season; whiskers are 95% ranges. 2025 was the quietest year.", h=6)
        ax = _ax(fig, th, (0.08, 0.2, 0.62, 0.6))
        show = ["published", "candidate", "persistence", "logistic"]
        for i, sc in enumerate(("2024", "2025", "2026")):
            for j, n in enumerate(show):
                r = T[(n, sc)]
                v = r["capture_top_5pct"] * 100
                ax.bar(i + (j - 1.5) * 0.2, v, 0.19, color=C[n], label=SHORT[n] if i == 0 else None,
                       yerr=[[v - r["capture_top_5pct_lo"] * 100], [r["capture_top_5pct_hi"] * 100 - v]],
                       ecolor=th["fg"], capsize=2)
        ax.set_xticks(range(3), [f"{s}\n(fire on 1 in {T[('published', s)]['fire_rate_one_in']:,.0f} cell-days)"
                                 for s in ("2024", "2025", "2026")])
        ax.set_ylabel("Fires caught in top 5% (%)"); ax.set_ylim(0, 50)
        ax.legend(fontsize=10.5, facecolor=th["bg"], labelcolor=th["fg"], edgecolor=th["muted"],
                  loc="upper left", bbox_to_anchor=(1.02, 1))
        _save(fig, out, "capture_by_season", theme)

        # 5 feature importance (published)
        fig = _fig(th, "What the published model leans on most (top 15 features)",
                   "longer bars mattered more to the model's splits; this is not cause and effect.", h=7)
        ax = _ax(fig, th, (0.36, 0.16, 0.58, 0.68))
        rows = [r for r in card["feature_importance"] if r["status"] == "published"]
        ax.barh(range(len(rows)), [r["share_of_total_gain"] * 100 for r in rows], color=C["published"])
        ax.set_yticks(range(len(rows)), [r["label"] for r in rows]); ax.invert_yaxis()
        ax.tick_params(axis="y", labelsize=10)
        ax.set_xlabel("Share of total gain (%)")
        _save(fig, out, "feature_importance", theme)

        # 6 cost-loss
        fig = _fig(th, "Cost-loss value: is acting on the forecast worth it?",
                   "1 = as good as a perfect forecast, 0 = no better than always or never patrolling; below 0 is worse.", h=6)
        ax = _ax(fig, th, (0.09, 0.2, 0.6, 0.6))
        for n in NAMES:
            c = [r for r in card["cost_loss_curves"] if r["key"] == n]
            ax.plot([r["cost_loss_ratio"] for r in c], [r["value"] for r in c], "o-", color=C[n], label=SHORT[n], lw=2)
        ax.set_xscale("log"); ax.axhline(0, color=th["muted"], lw=1); ax.set_ylim(-0.6, 1)
        ax.xaxis.set_major_formatter(FuncFormatter(_plain))
        ax.set_xlabel("Cost of one patrol / loss it would prevent (ratio, log scale)")
        ax.set_ylabel("Value (unitless)")
        ax.legend(fontsize=10.5, facecolor=th["bg"], labelcolor=th["fg"], edgecolor=th["muted"],
                  loc="upper left", bbox_to_anchor=(1.02, 1))
        _save(fig, out, "cost_loss", theme)

        # 7 published vs candidate on new fires
        fig = _fig(th, "New fires: published vs candidate model, top 5% of cells",
                   "left: share of new fires caught; right: candidate minus published, 95% range. Right of 0 = candidate better.",
                   h=6)
        cmpr = {r["scope"]: r for r in card["published_vs_candidate"]}
        rows = [("2024_new_fires", "2024 new fires"), ("2025_new_fires", "2025 new fires"),
                ("2026_new_fires", "2026 new fires"), ("new_fires_only", "2024-2026 new fires"),
                ("all_seasons", "2024-2026 all fires")]
        ax = _ax(fig, th, (0.2, 0.2, 0.38, 0.6))
        ax2 = _ax(fig, th, (0.64, 0.2, 0.32, 0.6))
        for i, (sc, lab) in enumerate(rows):
            r = cmpr.get(sc)
            if r is None:
                continue
            ax.barh(i - 0.18, r["top_0.05_a"] * 100, 0.34, color=C["published"], label=SHORT["published"] if i == 0 else None)
            ax.barh(i + 0.18, r["top_0.05_b"] * 100, 0.34, color=C["candidate"], label=SHORT["candidate"] if i == 0 else None)
            g = (r["top_0.05_b"] - r["top_0.05_a"]) * 100
            ax2.errorbar(g, i, xerr=[[g - r["top_0.05_gap_lo"] * 100], [r["top_0.05_gap_hi"] * 100 - g]],
                         fmt="o", color=th["fg"], capsize=4, ms=7)
        ax.set_yticks(range(len(rows)), [lab for _, lab in rows]); ax.invert_yaxis()
        ax.set_xlabel("Caught in top 5% (%)"); ax.set_xlim(0, 45)
        ax.legend(fontsize=10, facecolor=th["bg"], labelcolor=th["fg"], edgecolor=th["muted"], loc="lower left",
                  bbox_to_anchor=(0, 1.0), ncol=2, frameon=False)
        ax2.axvline(0, color=th["muted"], lw=1.2)
        ax2.set_yticks(range(len(rows)), [""] * len(rows)); ax2.invert_yaxis()
        ax2.set_xlabel("Gap (percentage points)")
        _save(fig, out, "new_fires_comparison", theme)


# ------------------------------------------------------------------ SHOWCASE.md

def _pc(x, d=1):
    return "null" if x is None else f"{x * 100:.{d}f}%"


def write_md(card, out):
    T = {(r["key"], r["scope"]): r for r in card["test_metrics"] + card["baselines"]}
    P, Pn = T[("published", "all_seasons")], T[("published", "new_fires_only")]
    Sn, S = T[("persistence", "new_fires_only")], T[("persistence", "all_seasons")]
    sp = card["splits"]

    def rng(r, k, pct=True):
        f = (lambda v: f"{v * 100:.1f}%") if pct else (lambda v: f"{v:.4f}")
        return f"{f(r[k])} (95% range {f(r[k + '_lo'])} to {f(r[k + '_hi'])})"

    L = ["# Agnimarg wildfire forecast: what the numbers show", "",
         f"*Generated {card['generated_at']} by `{card['generated_by']}` (seed {card['seed']}). "
         "Every number here is in [model_card.json](model_card.json) and the CSV files next to it.*", "",
         "## Limits first", ""]
    L += [f"- {x}" for x in card["limits"]]
    L += ["", "## What was measured", "",
          f"The forecast gives every 1 km forest cell in Uttarakhand a fire-risk score for each day. We trained it on "
          f"fire seasons {sp['train'][0]}-{sp['train'][-1]}, calibrated its probabilities on {sp['calibration'][0]}, and "
          f"then tested it once on seasons {sp['test'][0]}-{sp['test'][-1]}, which it had never seen. "
          f"In those test seasons fire was seen on about 1 in {sp['test_base_fire_rate_one_in']:.0f} forest cell-days.",
          "",
          "Two models are shown. The **published** model (v20261205-1959) is what the product uses. The **candidate** "
          "(v20261211-0945) came out of fine-tuning; it did not clearly beat the published model under the team's "
          "shipping rule, so it is shown only for comparison.", "",
          "A \"new fire\" is a fire with no other fire within about 2 km in the previous 7 days: the hard case, "
          "because simply watching where fires already are cannot catch it.", "",
          "## Six headline numbers (published model, test seasons 2024-2026)", "",
          f"1. **Fires caught on the patrol list:** {rng(P, 'capture_top_5pct')} of fires were in the day's top 5% of "
          "forest cells.",
          f"2. **Fires caught in the top 1%:** {rng(P, 'capture_top_1pct')}.",
          f"3. **Ranking quality (PR-AUC):** {rng(P, 'pr_auc', False)}, about {P['lift_over_chance']:.0f} times "
          f"what random ranking scores ({P['lift_lo']:.0f}x to {P['lift_hi']:.0f}x).",
          f"4. **New fires caught in the top 5%:** {rng(Pn, 'capture_top_5pct')}.",
          f"5. **The same for the persistence rule** (rank by recent nearby fires): {rng(Sn, 'capture_top_5pct')} of "
          f"new fires, and {rng(S, 'capture_top_5pct')} of all fires.",
          f"6. **Calibration error (ECE):** {P['ece']:.5f} on a fire rate of {P['fire_rate']:.5f}; the highest "
          f"probability given to any cell-day was {_pc(P['highest_probability_given'])}. (No range is computed for ECE.)",
          "", "## What the model is good at", "",
          f"- **Ordering patrols.** {_pc(P['capture_top_5pct'])} of fires fall in the day's top 5% of cells, against "
          f"5% by chance and {_pc(T[('climatology', 'all_seasons')]['capture_top_5pct'])} for a cell's own fire history.",
          f"- **Catching new fires better than the persistence rule**: {_pc(Pn['capture_top_5pct'])} against "
          f"{_pc(Sn['capture_top_5pct'])} in the top 5%, and more than every other baseline "
          f"(best: {max((T[(b, 'new_fires_only')]['capture_top_5pct'], SHORT[b]) for b in BASELINES)[1]}, "
          f"{_pc(max(T[(b, 'new_fires_only')]['capture_top_5pct'] for b in BASELINES))}).",
          "", "## What it is not", "",
          f"- **Not a promise.** {_pc(1 - P['capture_top_5pct'])} of fires fall outside the top 5%. Low risk does "
          "not mean safe.",
          f"- **Modest absolute skill.** A PR-AUC of {P['pr_auc']:.3f} is {P['lift_over_chance']:.0f} times chance but "
          "small in absolute terms, because fire on any one cell-day is rare.",
          "- **Probabilities can run off by up to 2x** over a season. Treat them as a ranking with a rough scale.",
          "", "## Published and candidate side by side (all test seasons)", "",
          "| Model | Scope | PR-AUC (95% range) | Lift | Top 1% (95% range) | Top 5% (95% range) | Brier | ECE | Best cost-loss value |",
          "|---|---|---|---|---|---|---|---|---|"]
    for n in NAMES:
        for sc in ("all_seasons", "new_fires_only"):
            r = T[(n, sc)]
            L.append(f"| {LABEL[n]} | {'all fires' if sc == 'all_seasons' else 'new fires'} | "
                     f"{r['pr_auc']:.4f} ({r['pr_auc_lo']:.4f}-{r['pr_auc_hi']:.4f}) | {r['lift_over_chance']:.1f}x | "
                     f"{_pc(r['capture_top_1pct'])} ({_pc(r['capture_top_1pct_lo'])}-{_pc(r['capture_top_1pct_hi'])}) | "
                     f"{_pc(r['capture_top_5pct'])} ({_pc(r['capture_top_5pct_lo'])}-{_pc(r['capture_top_5pct_hi'])}) | "
                     f"{r['brier']:.6f} | {r['ece']:.6f} | {r['best_cost_loss_value']:.2f} |")
    L += ["", "Per-season numbers, calibration bins, the cost-loss curve and the region test are in the CSV files "
          "(see the table below). Published minus candidate gaps with 95% ranges: `published_vs_candidate.csv`.", "",
          "## Charts", "",
          "Each chart has a light and a dark version, as PNG (800 px wide) and SVG.", ""]
    for f, t in (("reliability", "Reliability curve"), ("capture_top5", "Top-5% capture, all and new fires"),
                 ("pr_auc", "PR-AUC against chance"), ("capture_by_season", "Capture by season"),
                 ("feature_importance", "Feature importance, published model"), ("cost_loss", "Cost-loss value curve"),
                 ("new_fires_comparison", "Published vs candidate on new fires")):
        L.append(f"![{t}]({f}_light.png)")
        L.append("")
    L += ["## Where each number comes from", "",
          "All files below are made by `python -m ml.make_showcase config/uttarakhand.yaml` from the model folders in "
          "data/processed/uttarakhand/models/ (not in git) and the table files; nothing is fitted.", "",
          "| Number | File (and field) | Computed by |", "|---|---|---|",
          "| Headlines 1-4, 6 | test_metrics.csv (key=published, scope=all_seasons / new_fires_only) | ml/make_showcase.py `score_scope` |",
          "| Headline 5 | baselines.csv (key=persistence) | ml/make_showcase.py `score_scope` |",
          "| Season sizes and fire rates | splits.csv | ml/make_showcase.py `compute` (reads table/*.parquet) |",
          "| Baselines | baselines.csv | ml/make_showcase.py with each run's saved baselines.joblib and calibrators.joblib |",
          "| Calibration bins | calibration_bins.csv | ml/metrics.py `reliability_table` |",
          "| Cost-loss curve | cost_loss_curves.csv | ml/metrics.py `relative_value` |",
          "| Published vs candidate gaps | published_vs_candidate.csv | ml/make_showcase.py `compare_fast` (tested equal to ml/compare_models.py `compare_block`) |",
          "| Region test | region_test.csv | ml/train.py `region_test` (published run's region_test.csv, read as is) |",
          "| Feature importance | feature_importance.csv | LightGBM `feature_importance('gain')` of each saved model |",
          "| Checks against docs/MODEL.md | model_md_quotes.csv | ml/make_showcase.py |", "",
          "## Discrepancies", ""]
    ck = card["checks"]
    L.append(f"{ck['values_checked_against_run_outputs']} recomputed values were compared with the files the training "
             f"and comparison runs wrote (relative tolerance 1e-6), and {len(ck['model_md_quotes'])} numbers quoted in "
             "docs/MODEL.md were compared at the precision shown there.")
    L.append("")
    if card["discrepancies"]:
        L += ["| What | This script | Other value | Source of other value | Explanation |", "|---|---|---|---|---|"]
        L += [f"| {d['what']} | {d['this_script']:.6g} | {d['other']:.6g} | {d['other_source']} | "
              f"{d['explanation'] or 'not yet explained'} |" for d in card["discrepancies"]]
    else:
        L.append("None: every recomputed value matches.")
    L += ["", "Other notes:"] + [f"- {x}" for x in ck["table_fingerprint_notes"]]
    L += ["", "## Not measured", ""] + [f"- **{x['item']}**: null — {x['reason']}."
                                        for x in card["not_measured"]]
    L += ["", "## Website sample data", "",
          "data/sample/uttarakhand/meta.json keeps `model_version: null`. Those files are synthetic, made by "
          "scripts/make_sample_web_data.py for a fresh clone without real data (risk.json says \"SAMPLE: synthetic "
          "numbers, not a model output\"), so no model version applies to them.", ""]
    with open(os.path.join(out, "SHOWCASE.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


# ------------------------------------------------------------------ main and --check

VOLATILE = {"generated_at", "library_versions"}


def clean(x):
    """JSON for browsers: NaN and infinity become null."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.floating, float)):
        return None if not math.isfinite(float(x)) else float(x)
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, np.bool_):
        return bool(x)
    return x


def _diff(a, b, path="", tol=1e-9):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in VOLATILE and not path:
                continue
            if k not in a or k not in b:
                out.append(f"{path}/{k}: present in only one")
            else:
                out += _diff(a[k], b[k], f"{path}/{k}", tol)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} vs {len(b)}")
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                out += _diff(x, y, f"{path}[{i}]", tol)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if not (math.isclose(a, b, rel_tol=tol, abs_tol=1e-12) or (math.isnan(a) and math.isnan(b))):
            out.append(f"{path}: committed {b} vs fresh {a}")
    elif a != b:
        out.append(f"{path}: committed {b!r} vs fresh {a!r}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--check", action="store_true", help="recompute and fail if docs/showcase/model_card.json differs")
    ap.add_argument("--render-only", action="store_true",
                    help="rewrite CSVs, charts and SHOWCASE.md from the existing model_card.json (no scoring)")
    a = ap.parse_args(argv)
    t0 = time.time()

    def say(m):
        print(f"[{time.time() - t0:6.0f} s] {m}", flush=True)

    if a.render_only:
        with open(os.path.join(OUT, "model_card.json"), encoding="utf-8") as f:
            card = json.load(f)
        for d in card["discrepancies"]:
            d["explanation"] = EXPLAIN.get(d["what"])
    else:
        card = clean(compute(load_config(a.config), say))
    if a.check:
        with open(os.path.join(OUT, "model_card.json"), encoding="utf-8") as f:
            committed = json.load(f)
        fresh = json.loads(json.dumps(card, allow_nan=False))
        diffs = _diff(fresh, committed)
        for d in diffs[:50]:
            print("DIFF", d)
        print(f"{len(diffs)} differences")
        return 1 if diffs else 0
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "model_card.json"), "w", encoding="utf-8") as f:
        json.dump(card, f, indent=1, allow_nan=False)
    write_csvs(card, OUT)
    charts(card, OUT)
    write_md(card, OUT)
    say(f"done: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
