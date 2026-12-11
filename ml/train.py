"""Train, calibrate and test the fire-risk models (docs/MODEL.md, section 3).

Which seasons do what (no season has two jobs):
  tune        train on seasons <= 2021, check on 2022: picks LightGBM settings and tree counts
              (skipped for LightGBM when model.chosen is set: the settings then come from
              ml/finetune.py, which checks on 2022 AND 2023 and never reads a test season)
  fit         the final models are trained on all training seasons (2018-2022)
  calibrate   turns scores into probabilities. Baselines: isotonic regression on the validation
              season (2023). LightGBM: model.calibration (default: the same isotonic on 2023; the
              fine-tuned setting is beta calibration on out-of-sample scores from several seasons,
              each scored by a model trained only on earlier seasons, "rolling origin")
  test        2024, 2025, 2026: scored once, at the end, never used to choose anything.
              Also scored on "new fires only" rows (no fire nearby in the previous days).

Models: climatology, the prototype heuristic, the persistence rule (fires nearby in the previous days),
logistic regression (baselines); LightGBM (main);
LightGBM with latitude/longitude (to see whether location memorising helps); XGBoost (cross-check).
Region test: LightGBM trained on one division (Garhwal or Kumaon) and tested on the other.

Ranking scores (PR-AUC, patrol capture) use each model's raw score; probability scores (Brier, ECE,
reliability, cost-loss value) use the calibrated probability.

Output: models/<version>/ in the region's output folder, with the models, calibrators,
metadata.yaml (seed, settings, library versions, SHA-256 of every input file), metrics.csv,
region_test.csv, feature_importance.csv, reliability.png and report.md.

Usage:  python -m ml.train config/uttarakhand.yaml
"""
from __future__ import annotations

import glob
import hashlib
import itertools
import os
import platform
import sys
import time
from datetime import datetime

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
import sklearn
import xgboost as xgb
import yaml
from sklearn.isotonic import IsotonicRegression

from imagery.grid import load_config
from ml import metrics as M
from ml import calibration as C
from ml.baselines import Climatology, heuristic_score, logistic_model, persistence_score

MODELS = ["climatology", "heuristic", "persistence", "logistic", "lightgbm", "lightgbm_location", "xgboost"]
BASELINES = ["climatology", "heuristic", "persistence", "logistic"]
RECENT = "nbr_fire_recent"


# ---------------------------------------------------------------- data and roles

def feature_list(mcfg: dict, with_location: bool = False) -> list[str]:
    feats = list(mcfg["features"]) + (list(mcfg["location_features"]) if with_location else [])
    bad = sorted(set(feats) & set(mcfg["never_features"]))
    if bad:
        raise ValueError(f"identifier or label columns listed as features: {bad}")
    if len(set(feats)) != len(feats):
        raise ValueError("a feature is listed twice")
    return feats


def roles(seasons: list[int], splits: dict, mcfg: dict) -> dict[str, list[int]]:
    """Which seasons each step may read. The test seasons appear only under 'test'."""
    s = sorted(seasons)
    r = {
        "tune_train": [x for x in s if x <= mcfg["tune_train_last_season"]],
        "tune_check": [x for x in s if x == mcfg["tune_check_season"]],
        "fit": [x for x in s if x <= splits["train_last_season"]],
        "calibrate": [x for x in s if x in splits["valid_seasons"]],
        "test": [x for x in s if x >= splits["test_first_season"]],
    }
    not_test = set(r["tune_train"]) | set(r["tune_check"]) | set(r["fit"]) | set(r["calibrate"])
    if not_test & set(r["test"]):
        raise ValueError("a test season is also used for tuning, fitting or calibration")
    if set(r["calibrate"]) & set(r["fit"]):
        raise ValueError("the calibration season is also a training season")
    return r


def load_seasons(table_dir: str, seasons: list[int], columns: list[str]) -> pd.DataFrame:
    parts = [pd.read_parquet(os.path.join(table_dir, f"{s}.parquet"), columns=columns) for s in seasons]
    return pd.concat(parts, ignore_index=True)


def guard(df: pd.DataFrame, allowed: list[int], step: str) -> pd.DataFrame:
    """Stop if a step is handed rows from a season it may not see."""
    extra = sorted(set(df["season"].unique()) - set(allowed))
    if extra:
        raise ValueError(f"{step}: rows from seasons {extra} are not allowed here")
    return df


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- models

def fit_lightgbm(X, y, w, params: dict, fixed: dict, seed: int, n_trees: int | None = None,
                 X_check=None, y_check=None, w_check=None, early_stop: int | None = None):
    p = {**fixed, **params, "random_state": seed}
    if n_trees is not None:
        p["n_estimators"] = int(n_trees)
    m = lgb.LGBMClassifier(**p)
    kw = {}
    if X_check is not None:
        kw = {"eval_set": [(X_check, y_check)], "eval_sample_weight": [w_check],
              "callbacks": [lgb.early_stopping(early_stop, verbose=False)]}
    m.fit(X, y, sample_weight=w, **kw)
    return m


def tune_lightgbm(tr: pd.DataFrame, ck: pd.DataFrame, feats: list[str], lcfg: dict, seed: int):
    grid = lcfg["grid"]
    rows, combos = [], []
    for combo in itertools.product(*grid.values()):
        params = dict(zip(grid.keys(), combo))
        combos.append(params)
        t0 = time.time()
        m = fit_lightgbm(tr[feats], tr["fire"], tr["weight"], params, lcfg["fixed"], seed,
                         X_check=ck[feats], y_check=ck["fire"], w_check=ck["weight"],
                         early_stop=lcfg["early_stopping_rounds"])
        p = m.predict_proba(ck[feats])[:, 1]
        rows.append({"combo": len(combos) - 1, **params, "n_trees": int(m.best_iteration_ or m.n_estimators),
                     "check_logloss": float(m.best_score_["valid_0"]["binary_logloss"]),
                     "check_pr_auc": M.average_precision(ck["fire"], p, ck["weight"]),
                     "seconds": round(time.time() - t0, 1)})
        print(f"  tune {params} -> trees {rows[-1]['n_trees']}, logloss {rows[-1]['check_logloss']:.6f}, "
              f"PR-AUC {rows[-1]['check_pr_auc']:.4f} ({rows[-1]['seconds']} s)", flush=True)
    res = pd.DataFrame(rows).sort_values("check_logloss", kind="stable").reset_index(drop=True)
    best = res.iloc[0]          # settings are taken from the original list, so ints stay ints
    return combos[int(best["combo"])], int(best["n_trees"]), res


def fit_xgboost(X, y, w, xcfg: dict, seed: int, n_trees: int | None = None,
                X_check=None, y_check=None, w_check=None):
    p = {**xcfg["fixed"], "random_state": seed}
    if n_trees is not None:
        p["n_estimators"] = int(n_trees)
    else:
        p["early_stopping_rounds"] = xcfg["early_stopping_rounds"]
    m = xgb.XGBClassifier(**p)
    if X_check is not None and n_trees is None:
        m.fit(X, y, sample_weight=w, eval_set=[(X_check, y_check)], sample_weight_eval_set=[w_check], verbose=False)
    else:
        m.fit(X, y, sample_weight=w, verbose=False)
    return m


class Scorer:
    """Holds every fitted model and gives raw scores for a block of rows."""

    def __init__(self, feats, feats_loc):
        self.feats, self.feats_loc, self.models = feats, feats_loc, {}

    def raw(self, name: str, df: pd.DataFrame) -> np.ndarray:
        m = self.models[name]
        if name == "climatology":
            return m.predict(df["cell_id"].to_numpy(), df["date"].dt.month.to_numpy())
        if name == "heuristic":
            return heuristic_score(df["tmax_c"], df["rh_min_pct"], df["wind_max_ms"])
        if name == "persistence":
            return persistence_score(df)
        X = df[self.feats_loc if name == "lightgbm_location" else self.feats]
        return m.predict_proba(X)[:, 1]


def calibrate(raw: np.ndarray, y, w) -> IsotonicRegression:
    return IsotonicRegression(y_min=0.0, y_max=1.0, increasing=True, out_of_bounds="clip").fit(raw, y, sample_weight=w)


def rolling_calibrator(fit, cal_df, S, ccfg, feats, best, lcfg, n_trees, seed, R, say):
    """LightGBM calibrator fitted on out-of-sample scores pooled over several seasons. Each season
    before the calibration season is scored by a model trained only on earlier seasons; the
    calibration season itself is scored by the final model (trained on all seasons before it).
    No test season can appear: the seasons must be training or calibration seasons."""
    seasons = sorted(int(x) for x in ccfg["lightgbm_seasons"])
    allowed = set(R["fit"]) | set(R["calibrate"])
    if not set(seasons) <= allowed or set(seasons) & set(R["test"]):
        raise ValueError(f"calibration seasons {seasons} must be training or calibration seasons")
    raws, ys, ws = [], [], []
    for s in seasons:
        if s in R["calibrate"]:
            ck, raw = cal_df, S.raw("lightgbm", cal_df)
        else:
            tr, ck = fit[fit["season"] < s], fit[fit["season"] == s]
            if tr.empty or ck.empty:
                raise ValueError(f"rolling calibration needs seasons before {s} and rows for {s}")
            raw = fit_lightgbm(tr[feats], tr["fire"], tr["weight"], best, lcfg["fixed"], seed, n_trees).predict_proba(ck[feats])[:, 1]
        raws.append(raw); ys.append(ck["fire"].to_numpy()); ws.append(ck["weight"].to_numpy(np.float64))
        say(f"  rolling calibration: scored season {s}")
    method = {"isotonic": C.Isotonic, "platt": C.Platt, "beta": C.Beta}[ccfg["method"]]
    cal = method().fit(np.concatenate(raws), np.concatenate(ys), np.concatenate(ws))
    say(f"LightGBM calibrated with {ccfg['method']} on seasons {seasons}")
    return cal


# ---------------------------------------------------------------- scoring

def score_block(y, w, day, raw: dict, cal: dict, mcfg: dict) -> list[dict]:
    rows = []
    for name in raw:
        p = cal[name]
        r = {"model": name,
             "pr_auc": M.average_precision(y, raw[name], w),
             "brier": M.brier(y, p, w),
             "ece": M.ece(y, p, w, mcfg["ece_bins"])}
        for s in mcfg["patrol_top_shares"]:
            r[f"capture_top_{s:g}"] = M.patrol_capture(y, raw[name], day, w, s)
        for a in mcfg["cost_loss_ratios"]:
            r[f"value_at_{a:g}"] = M.relative_value(y, p, a, w)
        rows.append(r)
    return rows


def bootstrap_block(y, w, day, raw: dict, cal: dict, reps: int, seed: int) -> pd.DataFrame:
    names = list(raw)
    y, w = np.asarray(y), np.asarray(w, dtype=np.float64)

    def one(mult):
        ww = w * mult
        keep = ww > 0
        out = []
        for n in names:
            out.append(M.average_precision(y[keep], raw[n][keep], ww[keep]))
            out.append(M.brier(y[keep], cal[n][keep], ww[keep]))
        return out

    b = M.bootstrap_days(day, one, reps, seed)
    rows = []
    for i, n in enumerate(names):
        ap, br = b[:, 2 * i], b[:, 2 * i + 1]
        rows.append({"model": n, "pr_auc_lo": np.percentile(ap, 2.5), "pr_auc_hi": np.percentile(ap, 97.5),
                     "brier_lo": np.percentile(br, 2.5), "brier_hi": np.percentile(br, 97.5)})
        if n != "lightgbm":
            d = b[:, 2 * names.index("lightgbm")] - ap
            rows[-1].update({"lgbm_minus_this_pr_auc_lo": np.percentile(d, 2.5),
                             "lgbm_minus_this_pr_auc_hi": np.percentile(d, 97.5)})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- main run

def run(cfg: dict, out_dir: str | None = None, models: list[str] | None = None, bootstrap: bool = True,
        region: bool = True) -> str:
    out_dir = out_dir or cfg["output_dir"]
    mcfg, tb, seed = cfg["model"], cfg["table"], int(cfg["seed"])
    models = models or MODELS
    table_dir = os.path.join(cfg["output_dir"], "table")
    seasons = sorted(int(os.path.basename(p)[:-8]) for p in glob.glob(os.path.join(table_dir, "*.parquet")))
    R = roles(seasons, tb["splits"], mcfg)
    feats, feats_loc = feature_list(mcfg), feature_list(mcfg, with_location=True)
    cols = sorted(set(["season", "date", "cell_id", "fire", "weight"] + feats_loc))
    dist = pd.read_parquet(os.path.join(cfg["output_dir"], "districts.parquet"), columns=["cell_id", "district", "division"])

    version = datetime.now().strftime("v%Y%m%d-%H%M")
    vdir = os.path.join(out_dir, "models", version)
    os.makedirs(vdir, exist_ok=False)
    log = []
    t_start = time.time()

    def say(msg):
        line = f"[{time.time() - t_start:7.0f} s] {msg}"
        print(line, flush=True)
        log.append(line)

    # 1. tune (2018-2021 -> 2022)
    say(f"roles: {R}")
    tr = guard(load_seasons(table_dir, R["tune_train"], cols), R["tune_train"], "tune")
    ck = guard(load_seasons(table_dir, R["tune_check"], cols), R["tune_check"], "tune check")
    say(f"tuning LightGBM on {len(tr)} rows, checking on {len(ck)} rows")
    chosen = mcfg.get("chosen")
    if chosen:
        best, n_trees = dict(chosen["params"]), int(chosen["n_trees"])
        tune_res = pd.DataFrame([{**best, "n_trees": n_trees, "source": chosen["source"]}])
        say(f"LightGBM settings from {chosen['source']}: {best}, {n_trees} trees")
    else:
        best, n_trees, tune_res = tune_lightgbm(tr, ck, feats, mcfg["lightgbm"], seed)
        say(f"chosen settings {best}, {n_trees} trees")
    tune_res.to_csv(os.path.join(vdir, "tuning.csv"), index=False)
    xgb_trees = None
    if "xgboost" in models:
        xm = fit_xgboost(tr[feats], tr["fire"], tr["weight"], mcfg["xgboost"], seed,
                         X_check=ck[feats], y_check=ck["fire"], w_check=ck["weight"])
        xgb_trees = int(xm.best_iteration) + 1
        say(f"XGBoost tree count from the check season: {xgb_trees}")
    del tr, ck

    # 2. fit final models (2018-2022)
    fit = guard(load_seasons(table_dir, R["fit"], cols), R["fit"], "fit")
    fit = fit.merge(dist, on="cell_id", how="left")
    say(f"fitting on {len(fit)} rows ({int(fit['fire'].sum())} fire rows)")
    S = Scorer(feats, feats_loc)
    lcfg = mcfg["lightgbm"]
    for name in models:
        t0 = time.time()
        if name == "climatology":
            S.models[name] = Climatology(mcfg["climatology_pseudo_days"]).fit(
                fit["cell_id"], fit["date"].dt.month, fit["fire"], fit["weight"])
        elif name in ("heuristic", "persistence"):
            S.models[name] = "no fitting"
        elif name == "logistic":
            S.models[name] = logistic_model(mcfg["logistic"]["C"], mcfg["logistic"]["max_iter"], seed).fit(
                fit[feats], fit["fire"], logisticregression__sample_weight=fit["weight"])
        elif name == "lightgbm":
            S.models[name] = fit_lightgbm(fit[feats], fit["fire"], fit["weight"], best, lcfg["fixed"], seed, n_trees)
        elif name == "lightgbm_location":
            S.models[name] = fit_lightgbm(fit[feats_loc], fit["fire"], fit["weight"], best, lcfg["fixed"], seed, n_trees)
        elif name == "xgboost":
            S.models[name] = fit_xgboost(fit[feats], fit["fire"], fit["weight"], mcfg["xgboost"], seed, n_trees=xgb_trees)
        say(f"  fitted {name} ({time.time() - t0:.0f} s)")

    # 3. calibrate on 2023
    cal_df = guard(load_seasons(table_dir, R["calibrate"], cols), R["calibrate"], "calibrate")
    cal_df = cal_df.merge(dist, on="cell_id", how="left")
    calibrators = {}
    for name in models:
        calibrators[name] = calibrate(S.raw(name, cal_df), cal_df["fire"], cal_df["weight"])
    say(f"calibrated on {len(cal_df)} rows of season {R['calibrate']}")
    ccfg = mcfg.get("calibration", {"method": "isotonic", "lightgbm_seasons": R["calibrate"]})
    old_lgbm_cal = calibrators.get("lightgbm")
    if "lightgbm" in models and (ccfg["method"] != "isotonic" or list(ccfg["lightgbm_seasons"]) != list(R["calibrate"])):
        calibrators["lightgbm"] = rolling_calibrator(fit, cal_df, S, ccfg, feats, best, lcfg, n_trees, seed, R, say)

    # save models before testing, so what is tested is exactly what is saved
    if "lightgbm" in S.models:
        S.models["lightgbm"].booster_.save_model(os.path.join(vdir, "lightgbm.txt"))
        imp = pd.DataFrame({"feature": feats,
                            "gain": S.models["lightgbm"].booster_.feature_importance("gain"),
                            "splits": S.models["lightgbm"].booster_.feature_importance("split")})
        imp.sort_values("gain", ascending=False).to_csv(os.path.join(vdir, "feature_importance.csv"), index=False)
    if "lightgbm_location" in S.models:
        S.models["lightgbm_location"].booster_.save_model(os.path.join(vdir, "lightgbm_location.txt"))
    if "xgboost" in S.models:
        S.models["xgboost"].save_model(os.path.join(vdir, "xgboost.json"))
    joblib.dump({k: v for k, v in S.models.items() if k in ("climatology", "logistic")}, os.path.join(vdir, "baselines.joblib"))
    joblib.dump(calibrators, os.path.join(vdir, "calibrators.joblib"))

    # 4. test, one season at a time
    metric_rows, boot_rows, pooled = [], [], {"y": [], "w": [], "day": [], "new": [], "old_cal": [],
                                              "raw": {n: [] for n in models}, "cal": {n: [] for n in models}}
    for s in R["test"]:
        te = guard(load_seasons(table_dir, [s], cols), [s], "test")
        raw = {n: S.raw(n, te) for n in models}
        cal = {n: calibrators[n].predict(raw[n]) for n in models}
        y, w, day = te["fire"].to_numpy(), te["weight"].to_numpy(np.float64), te["date"].to_numpy()
        for r in score_block(y, w, day, raw, cal, mcfg):
            metric_rows.append({"season": str(s), **r})
        if bootstrap:
            b = bootstrap_block(y, w, day, raw, cal, mcfg["bootstrap_reps"], seed)
            b.insert(0, "season", str(s))
            boot_rows.append(b)
        new = te[RECENT].to_numpy() == 0
        for r in score_block(y[new], w[new], day[new], {n: v[new] for n, v in raw.items()}, {n: v[new] for n, v in cal.items()}, mcfg):
            metric_rows.append({"season": f"{s} new fires", **r})
        pooled["y"].append(y); pooled["w"].append(w); pooled["day"].append(day); pooled["new"].append(new)
        if old_lgbm_cal is not None:
            pooled["old_cal"].append(old_lgbm_cal.predict(raw["lightgbm"]).astype(np.float32))
        for n in models:
            pooled["raw"][n].append(raw[n].astype(np.float32)); pooled["cal"][n].append(cal[n].astype(np.float32))
        say(f"tested season {s}: {len(te)} rows, {int(y.sum())} fire rows")
        del te
    y, w, day, new = (np.concatenate(pooled[k]) for k in ("y", "w", "day", "new"))
    raw = {n: np.concatenate(v) for n, v in pooled["raw"].items()}
    cal = {n: np.concatenate(v) for n, v in pooled["cal"].items()}
    for r in score_block(y, w, day, raw, cal, mcfg):
        metric_rows.append({"season": "all test", **r})
    for r in score_block(y[new], w[new], day[new], {n: v[new] for n, v in raw.items()}, {n: v[new] for n, v in cal.items()}, mcfg):
        metric_rows.append({"season": "all test new fires", **r})
    if bootstrap:
        b = bootstrap_block(y, w, day, raw, cal, mcfg["bootstrap_reps"], seed)
        b.insert(0, "season", "all test")
        boot_rows.append(b)
        b = bootstrap_block(y[new], w[new], day[new], {n: v[new] for n, v in raw.items()}, {n: v[new] for n, v in cal.items()},
                            mcfg["bootstrap_reps"], seed)
        b.insert(0, "season", "all test new fires")
        boot_rows.append(b)
    cal_cmp = None
    if pooled["old_cal"] and calibrators["lightgbm"] is not old_lgbm_cal:
        old = np.concatenate(pooled["old_cal"])
        cal_cmp = pd.DataFrame([
            {"calibration": f"{ccfg['method']} on {list(ccfg['lightgbm_seasons'])} (used)", "brier": M.brier(y, cal["lightgbm"], w),
             "ece": M.ece(y, cal["lightgbm"], w, mcfg["ece_bins"]), "max_probability": float(cal["lightgbm"].max())},
            {"calibration": f"isotonic on {R['calibrate']} (previous method, for reference only)", "brier": M.brier(y, old, w),
             "ece": M.ece(y, old, w, mcfg["ece_bins"]), "max_probability": float(old.max())}])
        cal_cmp.to_csv(os.path.join(vdir, "calibration_compare.csv"), index=False)
    met = pd.DataFrame(metric_rows)
    if bootstrap:
        met = met.merge(pd.concat(boot_rows), on=["season", "model"], how="left")
    met.to_csv(os.path.join(vdir, "metrics.csv"), index=False)
    rel = pd.concat([M.reliability_table(y, cal[n], w, mcfg["ece_bins"]).assign(model=n) for n in models])
    rel.to_csv(os.path.join(vdir, "reliability.csv"), index=False)
    _plot_reliability(rel, os.path.join(vdir, "reliability.png"))
    say("test scoring done")
    del pooled, raw, cal, new

    # 5. region test (Garhwal <-> Kumaon), LightGBM without location
    reg = None
    if "lightgbm" in models and region:
        reg = region_test(cfg, fit, cal_df, table_dir, R, cols, dist, feats, best, n_trees, say)
        reg.to_csv(os.path.join(vdir, "region_test.csv"), index=False)

    # 6. metadata and report
    inputs = sorted(glob.glob(os.path.join(table_dir, "*.parquet"))) + [os.path.join(cfg["output_dir"], "districts.parquet")]
    meta = {
        "version": version, "created": datetime.now().isoformat(timespec="seconds"), "seed": seed,
        "roles": R, "features": feats, "location_features": mcfg["location_features"],
        "lightgbm_settings": {**lcfg["fixed"], **best, "n_estimators": n_trees}, "xgboost_trees": xgb_trees,
        "lightgbm_calibration": ccfg,
        "run_options": {"models": list(models), "bootstrap": bootstrap, "region_test": bool(region)},
        "model_config": mcfg, "rows": {"fit": len(fit), "calibrate": len(cal_df)},
        "libraries": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                      "scikit-learn": sklearn.__version__, "lightgbm": lgb.__version__, "xgboost": xgb.__version__},
        "inputs_sha256": {os.path.relpath(p).replace("\\", "/"): sha256(p) for p in inputs},
        "log": log,
    }
    with open(os.path.join(vdir, "metadata.yaml"), "w", encoding="utf-8") as f:
        yaml.safe_dump(meta, f, sort_keys=False, allow_unicode=True)
    _write_report(vdir, met, tune_res, reg, meta, cal_cmp)
    say(f"done: {vdir}")
    return vdir


def region_test(cfg, fit, cal_df, table_dir, R, cols, dist, feats, best, n_trees, say) -> pd.DataFrame:
    """Train on one division, test on the other; compare with a model trained on the test
    division itself and with the baselines there."""
    mcfg, seed = cfg["model"], int(cfg["seed"])
    a, b = mcfg["region_test"]["a"], mcfg["region_test"]["b"]
    lcfg = mcfg["lightgbm"]
    fitted, cals = {}, {}
    for div in (a, b):
        f, c = fit[fit["division"] == div], cal_df[cal_df["division"] == div]
        m = fit_lightgbm(f[feats], f["fire"], f["weight"], best, lcfg["fixed"], seed, n_trees)
        fitted[div], cals[div] = m, calibrate(m.predict_proba(c[feats])[:, 1], c["fire"], c["weight"])
        clim = Climatology(mcfg["climatology_pseudo_days"]).fit(f["cell_id"], f["date"].dt.month, f["fire"], f["weight"])
        heur_cal = calibrate(heuristic_score(c["tmax_c"], c["rh_min_pct"], c["wind_max_ms"]), c["fire"], c["weight"])
        clim_cal = calibrate(clim.predict(c["cell_id"], c["date"].dt.month), c["fire"], c["weight"])
        fitted[f"clim_{div}"], cals[f"clim_{div}"] = clim, clim_cal
        cals[f"heur_{div}"] = heur_cal
        say(f"  region test: fitted on {div} ({len(f)} rows)")
    acc = {t: {"y": [], "w": [], "day": [], "raw": {}, "cal": {}} for t in (a, b)}
    for s in R["test"]:                                    # one season at a time, to save memory
        te = guard(load_seasons(table_dir, [s], cols), [s], "region test").merge(dist, on="cell_id", how="left")
        for target, other in ((b, a), (a, b)):
            t = te[te["division"] == target]
            A = acc[target]
            A["y"].append(t["fire"].to_numpy()); A["w"].append(t["weight"].to_numpy(np.float64)); A["day"].append(t["date"].to_numpy())
            parts = {}
            for label, div in ((f"lightgbm trained on {other}", other), (f"lightgbm trained on {target}", target)):
                r = fitted[div].predict_proba(t[feats])[:, 1]
                parts[label] = (r, cals[div].predict(r))
            r = fitted[f"clim_{target}"].predict(t["cell_id"], t["date"].dt.month)
            parts["climatology (own history)"] = (r, cals[f"clim_{target}"].predict(r))
            r = heuristic_score(t["tmax_c"], t["rh_min_pct"], t["wind_max_ms"])
            parts["heuristic"] = (r, cals[f"heur_{other}"].predict(r))
            for label, (r, c) in parts.items():
                A["raw"].setdefault(label, []).append(r)
                A["cal"].setdefault(label, []).append(c)
        del te
    rows = []
    for target in (b, a):
        A = acc[target]
        y, w, day = (np.concatenate(A[k]) for k in ("y", "w", "day"))
        raw = {k: np.concatenate(v) for k, v in A["raw"].items()}
        cal = {k: np.concatenate(v) for k, v in A["cal"].items()}
        for r in score_block(y, w, day, raw, cal, mcfg):
            rows.append({"tested_on": target, "test_rows": len(y), "fire_rows": int(y.sum()), **r})
        say(f"  region test: scored {target}")
    return pd.DataFrame(rows)


def _plot_reliability(rel: pd.DataFrame, path: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6, 6))
    lo = max(1e-6, min(rel["mean_predicted"].min(), rel["observed_rate"][rel["observed_rate"] > 0].min()) / 2)
    hi = min(1.0, max(rel["mean_predicted"].max(), rel["observed_rate"].max()) * 2)
    ax.plot([lo, hi], [lo, hi], color="grey", lw=1, ls="--", label="perfect")
    for n, g in rel.groupby("model", sort=False):
        ax.plot(g["mean_predicted"], g["observed_rate"].clip(lower=lo), marker="o", ms=3, lw=1, label=n)
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlim(lo, hi); ax.set_ylim(lo, hi)
    ax.set_xlabel("predicted probability (bin mean)"); ax.set_ylabel("observed fire rate")
    ax.set_title("Reliability, test seasons pooled (log scale)")
    ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(path, dpi=120); plt.close(fig)


def _md(df: pd.DataFrame) -> str:
    """A plain markdown table (no extra library needed)."""
    def cell(v):
        return f"{v:.5g}" if isinstance(v, (float, np.floating)) else str(v)
    head = "| " + " | ".join(df.columns) + " |"
    sep = "|" + "|".join("---" for _ in df.columns) + "|"
    body = ["| " + " | ".join(cell(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, sep, *body])


def _write_report(vdir, met, tune_res, reg, meta, cal_cmp=None):
    show = ["season", "model", "pr_auc", "pr_auc_lo", "pr_auc_hi", "brier", "ece",
            "capture_top_0.01", "capture_top_0.05", "value_at_0.001", "value_at_0.01"]
    show = [c for c in show if c in met.columns]
    lines = [f"# Model run {meta['version']}", "", f"Created {meta['created']}, seed {meta['seed']}.", "",
             "## Test results", "", _md(met[show]), "",
             "## LightGBM settings", "", _md(tune_res), ""]
    if cal_cmp is not None:
        lines += ["## LightGBM calibration on the test seasons (method fixed beforehand; old method shown for reference)", "",
                  _md(cal_cmp), ""]
    if reg is not None:
        lines += ["## Region test", "", _md(reg[["tested_on", "model", "pr_auc", "brier", "ece", "capture_top_0.01", "capture_top_0.05"]]), ""]
    lines += ["## Run log", "", "```", *meta["log"], "```", ""]
    with open(os.path.join(vdir, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    cfg = load_config(sys.argv[1])
    run(cfg, sys.argv[2] if len(sys.argv) > 2 else None)
