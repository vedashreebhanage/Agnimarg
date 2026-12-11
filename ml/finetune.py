"""Model fine-tuning experiments that never read the test seasons.

Every choice made here (calibration method, feature groups, LightGBM settings) is made on
DEVELOPMENT checks only, so the test seasons (2024 onward) stay untouched until the final run of
ml/train.py, where they are scored once:

  check A: train on seasons up to 2021, score season 2022
  check B: train on seasons up to 2022, score season 2023

Experiments (each writes <name>.csv and <name>.md to <output_dir>/finetune/):

  persistence  How much of the model's skill is "fire already burning nearby"? Compares the full
               model, the model without the recent-nearby-fire feature, the model without any
               fire-history feature, and a no-model persistence rule (rank cells by fires nearby in
               the previous days, ties broken by the cell's fire history). Scores on all rows and on
               "new fire" rows (no fire nearby in the previous days), with day-resampled 95% ranges
               for the model-minus-rule gap.
  calibration  Which way of turning scores into probabilities holds up in a later season?
               Out-of-sample scores for each season come from a model trained only on earlier
               seasons ("rolling origin"). Each method is fitted on earlier seasons' scores and
               scored on the next season: on the previous season only, or on all earlier ones.
  lag          How much skill comes from same-day weather? Live use has only a forecast of it.
               Compares the model with and without same-day weather: the gap bounds what a
               forecast-weather source can be worth (and what is lost if the forecast is poor).
  features     Current features versus current + season-long dryness / neighbourhood terrain
               (ml/features_extra.py), all rows and new fires only.
  tuning       A wider LightGBM search for the current features and for current + new features,
               scored on both checks and ranked by mean lift (PR-AUC / fire rate).

Jargon: PR-AUC = how well fire cell-days are ranked above no-fire ones (higher is better; chance
is the fire rate). Capture = share of fire cell-days that fall in the day's top 1% / 5% of cells.
Brier = mean squared error of the probability. ECE = average gap between predicted and observed
fire rate. Log loss = penalty for confident wrong probabilities.

Usage:  python -m ml.finetune config/uttarakhand.yaml <experiment> <models/vYYYYMMDD-HHMM>
The model folder supplies the current LightGBM settings and tree count (no tuning is reused from
test results: those settings were chosen on 2022 alone).
"""
from __future__ import annotations

import glob
import itertools
import os
import sys
import time

import numpy as np
import pandas as pd
import yaml

from imagery.grid import load_config
from ml import calibration as C
from ml import metrics as M
from ml.baselines import persistence_score  # noqa: F401  (re-exported for tests)
from ml.features_extra import DRYNESS, TERRAIN_NBR
from ml.features_weather import SAME_DAY
from ml.train import feature_list, fit_lightgbm, guard, load_seasons

RECENT = "nbr_fire_recent"
HISTORY_FEATURES = ["nbr_fire_recent", "fire_days_season_so_far", "fire_days_last_season", "fire_rate_prior_seasons"]


# ---------------------------------------------------------------- seasons

def dev_seasons(seasons: list[int], test_first: int) -> list[int]:
    """Seasons an experiment may read: everything before the first test season."""
    return sorted(s for s in seasons if s < test_first)


def dev_checks(dev: list[int], checks: list[int]) -> list[tuple[list[int], int]]:
    """(train seasons, check season) pairs: each check season is predicted by a model trained only on
    earlier seasons. Refuses a check season outside the development seasons."""
    out = []
    for c in checks:
        if c not in dev:
            raise ValueError(f"check season {c} is not a development season {dev}")
        tr = [s for s in dev if s < c]
        if not tr:
            raise ValueError(f"check season {c} has no earlier season to train on")
        out.append((tr, c))
    return out


# ---------------------------------------------------------------- scores

def rank_scores(y, w, day, s, shares) -> dict:
    r = {"pr_auc": M.average_precision(y, s, w)}
    for sh in shares:
        r[f"top_{sh:g}"] = M.patrol_capture(y, s, day, w, sh)
    return r


def gap_range(y, w, day, a, b, share, reps, seed) -> tuple[float, float]:
    """95% day-resampled range of capture(a) - capture(b) at `share`."""
    def one(mult):
        ww = w * mult
        k = ww > 0
        return [M.patrol_capture(y[k], a[k], day[k], ww[k], share) - M.patrol_capture(y[k], b[k], day[k], ww[k], share),
                M.average_precision(y[k], a[k], ww[k]) - M.average_precision(y[k], b[k], ww[k])]
    g = M.bootstrap_days(day, one, reps, seed)
    return (float(np.percentile(g[:, 0], 2.5)), float(np.percentile(g[:, 0], 97.5)),
            float(np.percentile(g[:, 1], 2.5)), float(np.percentile(g[:, 1], 97.5)))


# ---------------------------------------------------------------- experiments

def run_persistence(data, checks, feats, settings, seed, mcfg, reps):
    variants = {"model: all features": feats,
                "model: without recent nearby fires": [f for f in feats if f != RECENT],
                "model: without any fire history": [f for f in feats if f not in HISTORY_FEATURES]}
    rows = []
    for tr_s, ck_s in checks:
        tr, ck = data[data["season"].isin(tr_s)], data[data["season"] == ck_s]
        y, w, day = ck["fire"].to_numpy(), ck["weight"].to_numpy(np.float64), ck["date"].to_numpy()
        new = ck[RECENT].to_numpy() == 0
        scores = {"rule: persistence (no model)": persistence_score(ck)}
        for name, vf in variants.items():
            m = fit_lightgbm(tr[vf], tr["fire"], tr["weight"], {}, settings, seed)
            scores[name] = m.predict_proba(ck[vf])[:, 1]
            print(f"  check {ck_s}: {name} fitted", flush=True)
        for name, s in scores.items():
            for subset, k in (("all rows", np.ones(len(y), bool)), ("new fires only", new)):
                rows.append({"check": ck_s, "subset": subset, "method": name,
                             "fire_share": float(y[k].sum() / y.sum()),
                             **rank_scores(y[k], w[k], day[k], s[k], mcfg["patrol_top_shares"])})
        for subset, k in (("all rows", np.ones(len(y), bool)), ("new fires only", new)):
            lo, hi, plo, phi = gap_range(y[k], w[k], day[k], scores["model: all features"][k],
                                         scores["rule: persistence (no model)"][k], 0.05, reps, seed)
            rows.append({"check": ck_s, "subset": subset, "method": "gap: model minus rule (95% range)",
                         "pr_auc": f"{plo:+.4f} to {phi:+.4f}", "top_0.05": f"{lo:+.3f} to {hi:+.3f}"})
    return pd.DataFrame(rows)


def rolling_scores(data, seasons, feats, settings, seed) -> dict[int, tuple]:
    """Out-of-sample raw scores per season from a model trained on all earlier seasons."""
    out = {}
    for s in seasons:
        tr, ck = data[data["season"] < s], data[data["season"] == s]
        m = fit_lightgbm(tr[feats], tr["fire"], tr["weight"], {}, settings, seed)
        out[s] = (m.predict_proba(ck[feats])[:, 1], ck["fire"].to_numpy(), ck["weight"].to_numpy(np.float64))
        print(f"  rolling scores for {s} (trained on {sorted(tr['season'].unique().tolist())})", flush=True)
    return out


def calibration_table(oos: dict[int, tuple], eval_seasons: list[int], bins: int) -> pd.DataFrame:
    """For each evaluation season, fit each method on (a) the previous season's out-of-sample scores
    and (b) all earlier seasons' scores, then score it on the evaluation season."""
    rows = []
    for e in eval_seasons:
        earlier = sorted(s for s in oos if s < e)
        if not earlier:
            raise ValueError(f"no earlier out-of-sample season to calibrate {e}")
        s_e, y_e, w_e = oos[e]
        rate = float(np.average(y_e, weights=w_e))
        for fit_name, fit_s in (("previous season only", earlier[-1:]), ("all earlier seasons", earlier)):
            fs = np.concatenate([oos[s][0] for s in fit_s])
            fy = np.concatenate([oos[s][1] for s in fit_s])
            fw = np.concatenate([oos[s][2] for s in fit_s])
            for mname, cls in C.METHODS.items():
                p = cls().fit(fs, fy, fw).predict(s_e)
                hi = p >= 0.02           # the band the current model under-predicts most
                rows.append({"evaluated_on": e, "fitted_on": fit_name, "fit_seasons": ",".join(map(str, fit_s)),
                             "method": mname, "brier": C.brier(y_e, p, w_e), "log_loss": C.log_loss(y_e, p, w_e),
                             "ece": M.ece(y_e, p, w_e, bins),
                             "mean_predicted": float(np.average(p, weights=w_e)), "observed_rate": rate,
                             "max_probability": float(np.max(p)),
                             "share_at_2pct_or_more": float(w_e[hi].sum() / w_e.sum()),
                             "predicted_at_2pct_or_more": float(np.average(p[hi], weights=w_e[hi])) if hi.any() else float("nan"),
                             "observed_at_2pct_or_more": float(np.average(y_e[hi], weights=w_e[hi])) if hi.any() else float("nan")})
    return pd.DataFrame(rows)


def run_lag(data, checks, feats, settings, seed, mcfg):
    variants = {"with same-day weather (ERA5, as trained)": feats,
                "without same-day weather (history only)": [f for f in feats if f not in SAME_DAY]}
    rows = []
    for tr_s, ck_s in checks:
        tr, ck = data[data["season"].isin(tr_s)], data[data["season"] == ck_s]
        y, w, day = ck["fire"].to_numpy(), ck["weight"].to_numpy(np.float64), ck["date"].to_numpy()
        new = ck[RECENT].to_numpy() == 0
        for name, vf in variants.items():
            s = fit_lightgbm(tr[vf], tr["fire"], tr["weight"], {}, settings, seed).predict_proba(ck[vf])[:, 1]
            for subset, k in (("all rows", np.ones(len(y), bool)), ("new fires only", new)):
                rows.append({"check": ck_s, "subset": subset, "model": name,
                             **rank_scores(y[k], w[k], day[k], s[k], mcfg["patrol_top_shares"])})
            print(f"  check {ck_s}: {name} done", flush=True)
    return pd.DataFrame(rows)


def run_features(data, checks, feats, settings, seed, mcfg):
    """Current features versus current + each new group (ml/features_extra.py), same settings."""
    variants = {"current features": feats,
                "+ season-long dryness": feats + DRYNESS,
                "+ neighbourhood terrain": feats + TERRAIN_NBR,
                "+ both": feats + DRYNESS + TERRAIN_NBR}
    rows = []
    for tr_s, ck_s in checks:
        tr, ck = data[data["season"].isin(tr_s)], data[data["season"] == ck_s]
        y, w, day = ck["fire"].to_numpy(), ck["weight"].to_numpy(np.float64), ck["date"].to_numpy()
        new = ck[RECENT].to_numpy() == 0
        for name, vf in variants.items():
            p = fit_lightgbm(tr[vf], tr["fire"], tr["weight"], {}, settings, seed).predict_proba(ck[vf])[:, 1]
            for subset, k in (("all rows", np.ones(len(y), bool)), ("new fires only", new)):
                rows.append({"check": ck_s, "subset": subset, "features": name, "n": len(vf),
                             "log_loss": C.log_loss(y[k], p[k], w[k]),
                             **rank_scores(y[k], w[k], day[k], p[k], mcfg["patrol_top_shares"])})
            print(f"  check {ck_s}: {name} done", flush=True)
    return pd.DataFrame(rows)


def run_tuning(data, checks, feature_sets: dict, lcfg, grid, seed, mcfg):
    """Every combination of `grid`, for each feature set, on both checks; tree count by early stopping
    on each check season. Ranked by mean LIFT (PR-AUC divided by the check season's fire rate), so a
    busy and a quiet season count equally; log loss, capture and new-fire scores are reported alongside.
    The ranking rule is fixed here, before the results are seen."""
    rows = []
    combos = [dict(zip(grid, c)) for c in itertools.product(*grid.values())]
    total = len(combos) * len(feature_sets)
    n = 0
    for fs_name, feats in feature_sets.items():
        for i, params in enumerate(combos):
            n += 1
            per = []
            for tr_s, ck_s in checks:
                tr, ck = data[data["season"].isin(tr_s)], data[data["season"] == ck_s]
                t0 = time.time()
                m = fit_lightgbm(tr[feats], tr["fire"], tr["weight"], params, lcfg["fixed"], seed,
                                 X_check=ck[feats], y_check=ck["fire"], w_check=ck["weight"],
                                 early_stop=lcfg["early_stopping_rounds"])
                p = m.predict_proba(ck[feats])[:, 1]
                y, w, day = ck["fire"].to_numpy(), ck["weight"].to_numpy(np.float64), ck["date"].to_numpy()
                new = ck[RECENT].to_numpy() == 0
                rate = float(np.average(y, weights=w))
                ap = M.average_precision(y, p, w)
                per.append({"check": ck_s, "n_trees": int(m.best_iteration_ or m.n_estimators),
                            "log_loss": float(m.best_score_["valid_0"]["binary_logloss"]),
                            "pr_auc": ap, "lift": ap / rate,
                            "top_0.05": M.patrol_capture(y, p, day, w, 0.05),
                            "new_top_0.05": M.patrol_capture(y[new], p[new], day[new], w[new], 0.05),
                            "seconds": time.time() - t0})
            row = {"feature_set": fs_name, "combo": i, **params}
            for r in per:
                for k in ("n_trees", "log_loss", "pr_auc", "top_0.05", "new_top_0.05"):
                    row[f"{k}_{r['check']}"] = r[k]
            for k in ("lift", "log_loss", "top_0.05", "new_top_0.05"):
                row[f"mean_{k}"] = float(np.mean([r[k] for r in per]))
            rows.append(row)
            print(f"  [{n}/{total}] {fs_name} {params}: lift {row['mean_lift']:.2f}, top 5% {row['mean_top_0.05']:.3f}, "
                  f"new fires top 5% {row['mean_new_top_0.05']:.3f} ({sum(r['seconds'] for r in per):.0f} s)", flush=True)
    return pd.DataFrame(rows).sort_values(["mean_lift", "mean_log_loss"], ascending=[False, True], kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------- report

def md_table(df: pd.DataFrame) -> str:
    def fmt(v):
        return f"{v:.4f}" if isinstance(v, float) else str(v)
    lines = ["| " + " | ".join(df.columns) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(fmt(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join(lines)


def run(cfg: dict, experiment: str, base_model_dir: str) -> pd.DataFrame:
    mcfg, tb, seed = cfg["model"], cfg["table"], int(cfg["seed"])
    fcfg = mcfg["finetune"]
    with open(os.path.join(base_model_dir, "metadata.yaml"), encoding="utf-8") as f:
        settings = yaml.safe_load(f)["lightgbm_settings"]
    feats = feature_list(mcfg)
    table_dir = os.path.join(cfg["output_dir"], "table")
    seasons = sorted(int(os.path.basename(p)[:-8]) for p in glob.glob(os.path.join(table_dir, "*.parquet")))
    dev = dev_seasons(seasons, tb["splits"]["test_first_season"])
    checks = dev_checks(dev, fcfg["check_seasons"])
    extra = DRYNESS + TERRAIN_NBR if experiment in ("features", "tuning") else []
    cols = sorted(set(["season", "date", "cell_id", "fire", "weight"] + feats + extra))
    data = guard(load_seasons(table_dir, dev, cols), dev, f"finetune {experiment}")    # never a test season
    print(f"{experiment}: {len(data)} development rows, seasons {dev}, checks {[c for _, c in checks]}", flush=True)
    t0 = time.time()
    if experiment == "persistence":
        out = run_persistence(data, checks, feats, settings, seed, mcfg, fcfg["bootstrap_reps"])
    elif experiment == "calibration":
        oos = rolling_scores(data, fcfg["calibration_score_seasons"], feats, settings, seed)
        out = calibration_table(oos, fcfg["calibration_eval_seasons"], mcfg["ece_bins"])
    elif experiment == "lag":
        out = run_lag(data, checks, feats, settings, seed, mcfg)
    elif experiment == "features":
        out = run_features(data, checks, feats, settings, seed, mcfg)
    elif experiment == "tuning":
        sets = {"current": feats, "current + dryness + terrain": feats + DRYNESS + TERRAIN_NBR}
        out = run_tuning(data, checks, sets, mcfg["lightgbm"], fcfg["tuning_grid"], seed, mcfg)
    else:
        raise ValueError(f"unknown experiment {experiment!r}")
    od = os.path.join(cfg["output_dir"], "finetune")
    os.makedirs(od, exist_ok=True)
    out.to_csv(os.path.join(od, f"{experiment}.csv"), index=False)
    with open(os.path.join(od, f"{experiment}.md"), "w", encoding="utf-8") as f:
        f.write(f"# Fine-tuning experiment: {experiment}\n\nDevelopment seasons only ({dev}); test seasons not read. "
                f"Base settings from {os.path.basename(base_model_dir)}. Seed {seed}. {time.time() - t0:.0f} s.\n\n"
                + md_table(out) + "\n")
    print(f"done in {time.time() - t0:.0f} s: {od}", flush=True)
    return out


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: python -m ml.finetune config/uttarakhand.yaml <persistence|calibration|lag|features|tuning> <models/vYYYYMMDD-HHMM>")
    run(load_config(sys.argv[1]), sys.argv[2], sys.argv[3])
