"""Compare two saved LightGBM model versions on the test seasons, on all fires and on new fires.

This is the shipping check ("a new model ships only if it beats the current one on held-out
years with confidence ranges"). It measures; it chooses nothing, so it fits nothing and
changes no settings. Both models rank by their raw score.

New fires: rows with no fire nearby in the previous 7 days (nbr_fire_recent == 0).
Ranges: whole days drawn with replacement; the gap (b minus a) is computed on the same draws.

Usage:
    python -m ml.compare_models config/uttarakhand.yaml <version_a> <version_b> [reps]
Writes compare_<a>_vs_<b>.csv and .md into the models folder.
"""
from __future__ import annotations

import os
import sys
import time

import lightgbm as lgb
import numpy as np
import pandas as pd
import yaml

from imagery.grid import load_config
from ml import metrics as M
from ml.train import RECENT, guard, load_seasons, roles

SHARES = (0.01, 0.05)


def day_capture_parts(y, p, day, w, share):
    """Per day: weighted fires inside the day's top `share` of cells, and all weighted fires.
    A day-level resample multiplies a whole day's weights by one number, which leaves the
    day's ranking and top-share set unchanged, so capture under resampling is
    sum(m_d * inside_d) / sum(m_d * fires_d)."""
    df = pd.DataFrame({"y": np.asarray(y, np.float64), "p": np.asarray(p), "d": np.asarray(day),
                       "w": np.asarray(w, np.float64)})
    df = df.sort_values(["d", "p"], ascending=[True, False], kind="stable")
    cw = df.groupby("d")["w"].cumsum()
    tot = df.groupby("d")["w"].transform("sum")
    df["inside"] = ((cw - df["w"]) < share * tot) * df["y"] * df["w"]
    df["fw"] = df["y"] * df["w"]
    g = df.groupby("d")[["inside", "fw"]].sum()
    return g.index.to_numpy(), g["inside"].to_numpy(), g["fw"].to_numpy()


def compare_block(y, w, day, pa, pb, reps, seed):
    row = {"fire_rows": int(y.sum()), "pr_auc_a": M.average_precision(y, pa, w), "pr_auc_b": M.average_precision(y, pb, w)}
    parts = {}
    for s in SHARES:
        for k, p in (("a", pa), ("b", pb)):
            d, ins, fw = day_capture_parts(y, p, day, w, s)
            parts[(s, k)] = (d, ins, fw)
            row[f"top_{s}_{k}"] = ins.sum() / fw.sum()
    uniq, inv = np.unique(np.asarray(day), return_inverse=True)
    rng = np.random.default_rng(seed)
    gaps = {"pr_auc": []} | {f"top_{s}": [] for s in SHARES}
    for _ in range(reps):
        cnt = np.bincount(rng.integers(0, len(uniq), len(uniq)), minlength=len(uniq)).astype(np.float64)
        m = cnt[inv]
        ww = w * m
        keep = ww > 0
        gaps["pr_auc"].append(M.average_precision(y[keep], pb[keep], ww[keep]) - M.average_precision(y[keep], pa[keep], ww[keep]))
        mday = pd.Series(cnt, index=uniq)
        for s in SHARES:
            cap = {}
            for k in ("a", "b"):
                d, ins, fw = parts[(s, k)]
                md = mday.reindex(d).to_numpy()
                cap[k] = (md * ins).sum() / (md * fw).sum()
            gaps[f"top_{s}"].append(cap["b"] - cap["a"])
    for g, v in gaps.items():
        row[f"{g}_gap_lo"], row[f"{g}_gap_hi"] = np.percentile(v, 2.5), np.percentile(v, 97.5)
    return row


def run(cfg: dict, va: str, vb: str, reps: int = 100) -> pd.DataFrame:
    t0 = time.time()
    mdir = os.path.join(cfg["output_dir"], "models")
    table_dir = os.path.join(cfg["output_dir"], "table")
    meta = {v: yaml.safe_load(open(os.path.join(mdir, v, "metadata.yaml"), encoding="utf-8")) for v in (va, vb)}
    boosters = {v: lgb.Booster(model_file=os.path.join(mdir, v, "lightgbm.txt")) for v in (va, vb)}
    seasons = sorted(int(os.path.basename(p)[:-8]) for p in os.listdir(table_dir) if p.endswith(".parquet"))
    test = roles(seasons, cfg["table"]["splits"], cfg["model"])["test"]
    for v in (va, vb):
        if list(meta[v]["roles"]["test"]) != test:
            raise ValueError(f"{v} was tested on {meta[v]['roles']['test']}, not {test}")
    cols = sorted({"season", "date", "fire", "weight", RECENT} | set(meta[va]["features"]) | set(meta[vb]["features"]))
    seed = int(cfg["seed"])
    rows, pooled = [], {k: [] for k in ("y", "w", "day", "pa", "pb", "new")}
    for s in test:
        te = guard(load_seasons(table_dir, [s], cols), test, "compare")
        pa = boosters[va].predict(te[meta[va]["features"]])
        pb = boosters[vb].predict(te[meta[vb]["features"]])
        y, w, day = te["fire"].to_numpy(), te["weight"].to_numpy(np.float64), te["date"].to_numpy()
        new = te[RECENT].to_numpy() == 0
        for k, v in zip(pooled, (y, w, day, pa, pb, new)):
            pooled[k].append(v)
        rows.append({"season": str(s), **compare_block(y, w, day, pa, pb, reps, seed)})
        rows.append({"season": f"{s} new fires", **compare_block(y[new], w[new], day[new], pa[new], pb[new], reps, seed)})
        print(f"[{time.time() - t0:6.0f} s] season {s} done", flush=True)
        del te
    y, w, day, pa, pb, new = (np.concatenate(pooled[k]) for k in pooled)
    rows.append({"season": "all test", **compare_block(y, w, day, pa, pb, reps, seed)})
    rows.append({"season": "all test new fires", **compare_block(y[new], w[new], day[new], pa[new], pb[new], reps, seed)})
    out = pd.DataFrame(rows)
    base = os.path.join(mdir, f"compare_{va}_vs_{vb}")
    out.to_csv(base + ".csv", index=False)
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(f"# {vb} (b) minus {va} (a), test seasons {test}\n\n"
                f"Raw LightGBM scores; 95% gap ranges from {reps} whole-day resamples (seed {seed}). "
                f"New fires = no fire nearby in the previous 7 days. {time.time() - t0:.0f} s.\n\n")
        f.write(out.to_markdown(index=False, floatfmt=".4g"))
        f.write("\n")
    print(f"[{time.time() - t0:6.0f} s] wrote {base}.csv/.md", flush=True)
    return out


if __name__ == "__main__":
    run(load_config(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 100)
