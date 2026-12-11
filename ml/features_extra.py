"""Extra features for the fine-tuning branch (step 4): season-long dryness and neighbourhood terrain.

Dryness (per ERA5-Land weather cell and day, built only from days BEFORE the prediction date, like
ml/features_weather.history_features):
  rain_180d_mm     rain over the previous 180 days
  rain_365d_mm     rain over the previous 365 days (did last year's monsoon fail?)
  rain_90d_ratio   previous-90-day rain divided by its normal for that weather cell and month,
                   (rain + 10) / (normal + 10). The normal uses only years up to `normal_last_date`
                   (the end of the last training season), so test-year weather never shapes it.
  kbdi_mm          Keetch-Byram Drought Index, metric form (0 = soil saturated, 203.2 mm = fully dry):
                   a running soil-moisture deficit that rises with heat and falls with rain.
                   Keetch & Byram 1968; metric version as in Crane 1982 / Janis et al. 2002.

Neighbourhood terrain (per 1 km cell, from the 1 km terrain and land-cover tables):
  tpi_5km_m        topographic position: cell elevation minus the mean of the 5 x 5 km block around it
                   (positive = ridge or upper slope, negative = valley)
  tpi_11km_m       the same over an 11 x 11 km block
  fuel_cont_5km    mean tree + shrub fraction over the 5 x 5 km block (how continuous the fuel is)

Neighbourhood weather is NOT added: an ERA5-Land weather cell is about 9 km wide, so the weather of
a 1 km cell's neighbours is almost always the same weather cell.

Usage:  python -m ml.features_extra config/uttarakhand.yaml
Output: weather_extra.parquet and terrain_nbr.parquet in the region's output folder.
"""
from __future__ import annotations

import glob
import os
import sys

import numpy as np
import pandas as pd
import yaml
from scipy.ndimage import uniform_filter

from imagery.grid import load_config

KBDI_MAX_MM = 203.2
KBDI_SPELL_ABSORB_MM = 5.08        # the first 5.08 mm of each rainy spell does not reduce the deficit
KBDI_RAIN_DAY_MM = 0.25            # below this a day counts as dry (ERA5-Land drizzles a little almost daily)
DRYNESS = ["rain_180d_mm", "rain_365d_mm", "rain_90d_ratio", "kbdi_mm"]
TERRAIN_NBR = ["tpi_5km_m", "tpi_11km_m", "fuel_cont_5km"]


def prior_sum(a: np.ndarray, k: int) -> np.ndarray:
    """Sum over days D-k .. D-1 (NaN for the first k days). a is (day, cell)."""
    c = np.concatenate([np.zeros_like(a[:1], dtype=np.float64), np.cumsum(a, axis=0, dtype=np.float64)])
    out = np.full(a.shape, np.nan)
    out[k:] = c[k:-1] - c[:-k - 1]
    return out


def kbdi(rain_mm: np.ndarray, tmax_c: np.ndarray, annual_rain_mm: np.ndarray) -> np.ndarray:
    """Keetch-Byram Drought Index as of the END of each day (mm, 0..203.2). Arrays are (day, cell);
    annual_rain_mm is (cell,). Starts at 0 (saturated) on day 0."""
    nd, nc = rain_mm.shape
    q = np.zeros(nc)
    spell = np.zeros(nc)          # rain so far in the current rainy spell
    used = np.zeros(nc)           # part of the spell already taken off q
    denom = 1.0 + 10.88 * np.exp(-0.001736 * annual_rain_mm)
    out = np.empty((nd, nc))
    for d in range(nd):
        p = rain_mm[d]
        wet = p >= KBDI_RAIN_DAY_MM
        spell = np.where(wet, spell + p, 0.0)
        net = np.where(wet, np.maximum(spell - KBDI_SPELL_ABSORB_MM, 0.0) - used, 0.0)
        used = np.where(wet, used + net, 0.0)
        q = np.maximum(q - net, 0.0)
        et = (KBDI_MAX_MM - q) * (0.968 * np.exp(0.0875 * tmax_c[d] + 1.5552) - 8.30) / denom * 1e-3
        q = np.clip(q + np.maximum(et, 0.0), 0.0, KBDI_MAX_MM)
        out[d] = q
    return out


def dryness(dates: pd.DatetimeIndex, rain: np.ndarray, tmax: np.ndarray, normal_last_date) -> dict:
    """All dryness features for day D from days before D. rain and tmax are (day, cell) over
    consecutive dates."""
    if len(dates) > 1 and not (np.diff(dates.values).astype("timedelta64[D]") == np.timedelta64(1, "D")).all():
        raise ValueError("dryness needs consecutive daily dates")
    r90 = prior_sum(rain, 90)
    in_normal = (dates <= pd.Timestamp(normal_last_date)) & ~np.isnan(r90).any(axis=1)
    months = dates.month.values
    normal = np.full(rain.shape, np.nan)
    for m in range(1, 13):
        ref = in_normal & (months == m)
        if not ref.any():
            raise ValueError(f"no normal-period days for month {m}")
        normal[months == m] = r90[ref].mean(axis=0)
    years_ref = in_normal.sum() / 365.25
    annual = rain[dates <= pd.Timestamp(normal_last_date)].sum(axis=0) / max(years_ref, 1e-9)
    k = kbdi(rain, tmax, annual)
    k_prior = np.vstack([np.full((1, rain.shape[1]), np.nan), k[:-1]])      # as of end of day D-1
    return {"rain_180d_mm": prior_sum(rain, 180), "rain_365d_mm": prior_sum(rain, 365),
            "rain_90d_ratio": (r90 + 10.0) / (normal + 10.0), "kbdi_mm": k_prior}


def block_mean(values: np.ndarray, valid: np.ndarray, size: int) -> np.ndarray:
    """Mean of valid cells in a size x size block around each cell (2-D arrays)."""
    v = np.where(valid, values, 0.0)
    s = uniform_filter(v, size=size, mode="constant")
    n = uniform_filter(valid.astype(np.float64), size=size, mode="constant")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, s / n, np.nan)


def terrain_neighbourhood(grid: pd.DataFrame, terrain: pd.DataFrame, nrow: int, ncol: int) -> pd.DataFrame:
    g = grid[["cell_id", "row", "col", "frac_tree", "frac_shrub"]].merge(terrain[["cell_id", "elev_mean_m"]], on="cell_id", how="left")
    elev = np.full((nrow, ncol), np.nan)
    fuel = np.full((nrow, ncol), np.nan)
    elev[g["row"], g["col"]] = g["elev_mean_m"]
    fuel[g["row"], g["col"]] = g["frac_tree"] + g["frac_shrub"]
    ev, fv = ~np.isnan(elev), ~np.isnan(fuel)
    tpi5 = elev - block_mean(elev, ev, 5)
    tpi11 = elev - block_mean(elev, ev, 11)
    fc5 = block_mean(fuel, fv, 5)
    r, c = g["row"].to_numpy(), g["col"].to_numpy()
    return pd.DataFrame({"cell_id": g["cell_id"].to_numpy(),
                         "tpi_5km_m": tpi5[r, c].astype(np.float32), "tpi_11km_m": tpi11[r, c].astype(np.float32),
                         "fuel_cont_5km": fc5[r, c].astype(np.float32)})


def build(cfg: dict) -> None:
    base = cfg["output_dir"]
    files = sorted(glob.glob(os.path.join(base, "weather_daily", "*.parquet")))
    w = pd.concat([pd.read_parquet(p, columns=["wcell", "date", "precip_mm", "tmax_c"]) for p in files], ignore_index=True)
    dates = pd.DatetimeIndex(np.sort(w["date"].unique()))
    cells = np.sort(w["wcell"].unique())
    rain = w.pivot(index="date", columns="wcell", values="precip_mm").reindex(index=dates, columns=cells).to_numpy(np.float64)
    tmax = w.pivot(index="date", columns="wcell", values="tmax_c").reindex(index=dates, columns=cells).to_numpy(np.float64)
    if np.isnan(rain).any() or np.isnan(tmax).any():
        raise ValueError("daily weather has gaps")
    normal_last = cfg["model"]["finetune"]["normal_last_date"]
    feats = dryness(dates, rain, tmax, normal_last)
    out = pd.DataFrame({"wcell": np.tile(cells, len(dates)).astype(np.int16),
                        "date": np.repeat(dates.values, len(cells))})
    for k_, v in feats.items():
        out[k_] = v.reshape(-1).astype(np.float32)
    out.to_parquet(os.path.join(base, "weather_extra.parquet"), index=False)
    print(out[DRYNESS].describe().T.round(2).to_string())

    with open(os.path.join(base, "grid_meta.yaml"), encoding="utf-8") as f:
        meta = yaml.safe_load(f)
    tn = terrain_neighbourhood(pd.read_parquet(os.path.join(base, "grid.parquet")),
                               pd.read_parquet(os.path.join(base, "terrain.parquet")), meta["nrow"], meta["ncol"])
    tn.to_parquet(os.path.join(base, "terrain_nbr.parquet"), index=False)
    print(tn[TERRAIN_NBR].describe().T.round(2).to_string())


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m ml.features_extra config/uttarakhand.yaml")
    build(load_config(sys.argv[1]))
