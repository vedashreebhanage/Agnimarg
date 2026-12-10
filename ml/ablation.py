"""Ablation and rolling-origin calibration for the LightGBM risk model (docs/BACKEND_PLAN.md, P1).

Two questions the audit raised (docs/PROJECT_AUDIT.md, section 3):

1. Does the model predict *new ignitions*, or mostly *fire that is already burning nearby*?
   The top feature is "fires within about 2 km in the previous 7 days". Each variant here drops a
   feature group and is scored twice: on all test rows, and on the "ignition-only" rows where no
   fire was seen nearby in the previous days (nbr_fire_recent == 0). Skill on that subset is the
   honest ignition skill.
2. Is calibrating on one quiet season (2023) the reason probabilities run low in busy years?
   "Rolling-origin" calibration trains on seasons before s, predicts season s, and pools these
   out-of-sample predictions over several seasons (model.ablation.calibration_seasons) before
   fitting the isotonic curve. The last fold (train to 2022, predict 2023) equals the single-season
   calibration, so the two can be compared directly. Caveat: fold models see less data than the
   final model, so their scores are slightly weaker; this is recorded in the report.

Test seasons are read once, at the end, exactly as in ml/train.py. LightGBM settings and tree count
are taken from a finished model folder (metadata.yaml), so no tuning happens here.

Usage:  python -m ml.ablation config/uttarakhand.yaml <path to models/vYYYYMMDD-HHMM>
Output: ablation.csv and ablation.md in that model folder.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd
import yaml

from imagery.grid import load_config
from ml import metrics as M
from ml.train import calibrate, feature_list, fit_lightgbm, guard, load_seasons, roles

IGNITION_COLUMN = "nbr_fire_recent"


def variants(feats: list[str], groups: dict[str, list[str]]) -> dict[str, list[str]]:
    """'full' plus one variant per group with that group's features removed."""
    out = {"full": list(feats)}
    for name, drop in groups.items():
        unknown = sorted(set(drop) - set(feats))
        if unknown:
            raise ValueError(f"ablation group {name!r} lists features the model does not use: {unknown}")
        kept = [f for f in feats if f not in drop]
        if not kept:
            raise ValueError(f"ablation group {name!r} removes every feature")
        out[name] = kept
    return out


def rolling_origin_scores(df: pd.DataFrame, cal_seasons: list[int], feats: list[str], settings: dict, seed: int):
    """Out-of-sample raw scores for each calibration season, from a model trained only on earlier
    seasons. Returns (raw, y, w). Raises if a season has no earlier training data."""
    raws, ys, ws = [], [], []
    for s in sorted(cal_seasons):
        tr, ck = df[df["season"] < s], df[df["season"] == s]
        if tr.empty or ck.empty:
            raise ValueError(f"rolling calibration needs seasons before {s} and rows for {s}")
        m = fit_lightgbm(tr[feats], tr["fire"], tr["weight"], {}, settings, seed)
        raws.append(m.predict_proba(ck[feats])[:, 1])
        ys.append(ck["fire"].to_numpy())
        ws.append(ck["weight"].to_numpy(np.float64))
    return np.concatenate(raws), np.concatenate(ys), np.concatenate(ws)


def score(y, w, day, raw, prob, mcfg) -> dict:
    r = {"rows": int(len(y)), "fire_rows": int(np.sum(y)),
         "pr_auc": M.average_precision(y, raw, w), "brier": M.brier(y, prob, w), "ece": M.ece(y, prob, w, mcfg["ece_bins"]),
         "max_probability": float(np.max(prob))}
    for share in mcfg["patrol_top_shares"]:
        r[f"capture_top_{share:g}"] = M.patrol_capture(y, raw, day, w, share)
    return r


def run(cfg: dict, version_dir: str) -> pd.DataFrame:
    mcfg, tb, seed = cfg["model"], cfg["table"], int(cfg["seed"])
    acfg = mcfg["ablation"]
    with open(os.path.join(version_dir, "metadata.yaml"), encoding="utf-8") as f:
        meta = yaml.safe_load(f)
    settings = meta["lightgbm_settings"]          # fixed settings + chosen values + tree count
    feats = feature_list(mcfg)
    table_dir = os.path.join(cfg["output_dir"], "table")
    seasons = sorted(int(os.path.basename(p)[:-8]) for p in __import__("glob").glob(os.path.join(table_dir, "*.parquet")))
    R = roles(seasons, tb["splits"], mcfg)
    cal_seasons = [s for s in acfg["calibration_seasons"] if s in seasons]
    if set(cal_seasons) & set(R["test"]):
        raise ValueError("a test season is listed as a calibration season")
    cols = sorted(set(["season", "date", "cell_id", "fire", "weight", IGNITION_COLUMN] + feats))

    train_seasons = sorted(set(R["fit"]) | set(cal_seasons))
    data = guard(load_seasons(table_dir, train_seasons, cols), train_seasons, "ablation fit")
    fit = data[data["season"].isin(R["fit"])]
    cal_valid = data[data["season"].isin(R["calibrate"])]

    tests = []
    for s in R["test"]:
        tests.append(guard(load_seasons(table_dir, [s], cols), [s], "ablation test"))   # test seasons: scoring only
    test = pd.concat(tests, ignore_index=True)
    y, w, day = test["fire"].to_numpy(), test["weight"].to_numpy(np.float64), test["date"].to_numpy()
    ignition_rows = (test[IGNITION_COLUMN].to_numpy() == 0)

    rows = []
    for vname, vfeats in variants(feats, acfg["groups"]).items():
        final = fit_lightgbm(fit[vfeats], fit["fire"], fit["weight"], {}, settings, seed)
        raw_test = final.predict_proba(test[vfeats])[:, 1]
        # single-season calibration (as in ml/train.py)
        single = calibrate(final.predict_proba(cal_valid[vfeats])[:, 1], cal_valid["fire"], cal_valid["weight"])
        # rolling-origin calibration
        r_raw, r_y, r_w = rolling_origin_scores(data, cal_seasons, vfeats, settings, seed)
        rolling = calibrate(r_raw, r_y, r_w)
        for cname, cal in (("single_season", single), ("rolling_origin", rolling)):
            prob = cal.predict(raw_test)
            for subset, mask in (("all_rows", np.ones(len(y), bool)), ("ignition_only", ignition_rows)):
                rows.append({"variant": vname, "features": len(vfeats), "calibration": cname, "subset": subset,
                             **score(y[mask], w[mask], day[mask], raw_test[mask], prob[mask], mcfg)})
        print(f"  {vname}: done", flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(os.path.join(version_dir, "ablation.csv"), index=False)
    _write_report(version_dir, out, cal_seasons)
    return out


def _write_report(version_dir: str, df: pd.DataFrame, cal_seasons: list[int]) -> None:
    lines = ["# Ablation and rolling-origin calibration", "",
             f"Rolling calibration seasons: {cal_seasons}. Test seasons are scored once.",
             "'ignition_only' = test rows with no fire within about 2 km in the previous days "
             f"({IGNITION_COLUMN} == 0). Fold models see less data than the final model, so rolling scores are slightly pessimistic.", ""]
    for subset in ("all_rows", "ignition_only"):
        lines += [f"## {subset}", "", df[df["subset"] == subset].drop(columns=["subset"]).round(5).to_markdown(index=False), ""]
    with open(os.path.join(version_dir, "ablation.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -m ml.ablation config/uttarakhand.yaml <models/vYYYYMMDD-HHMM>")
    run(load_config(sys.argv[1]), sys.argv[2])
