"""Prepare the small map-ready files the website reads (docs/WEBSITE.md, section 4.1).

The website never reads raw data. This step reads the processed data and writes, to the
`web.output_dir` folder in the region config:

  meta.json          region, data dates, build time, model version
  districts.geojson  district outlines (simplified) with their division
  cells.json         every forest cell that burned at least once: its 1 km square and fire days per season
  history.json       fire cell-days by season, month and district; repeat-fire cells
  detections.json    kept satellite detections from the last N days of label data
  villages.json      OpenStreetMap cities, towns and villages in the region (name, point)

Counts are forest fire cell-days (a 1 km forest cell with at least one kept detection on a local
date), the same unit the model predicts.

Usage:  python -m integration.publish_web config/uttarakhand.yaml
"""
from __future__ import annotations

import glob
import json
import os
import sys
from datetime import datetime

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml
from pyproj import Transformer

from imagery.grid import load_config, region_polygon
from ml.build_table import season_of

FILES = ["meta.json", "districts.geojson", "cells.json", "history.json", "detections.json", "villages.json", "risk.json"]


def write_json(out_dir: str, name: str, obj) -> str:
    """Write one of the known files, and only inside out_dir."""
    if name not in FILES:
        raise ValueError(f"unknown output file {name}")
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    return path


def cell_squares(x: np.ndarray, y: np.ndarray, size: float, crs: str) -> np.ndarray:
    """Corners of each cell square (centre x, y in metres) as (n, 4, 2) longitude/latitude,
    in the order SW, SE, NE, NW, rounded to 5 decimals (about 1 m)."""
    h = size / 2
    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    cx = np.stack([x - h, x + h, x + h, x - h], axis=1)
    cy = np.stack([y - h, y - h, y + h, y + h], axis=1)
    lon, lat = t.transform(cx, cy)
    return np.round(np.stack([lon, lat], axis=2), 5)


def fire_days(fires: pd.DataFrame, start, end, end_month: int) -> pd.DataFrame:
    """Forest fire cell-days between start and end, with season and month."""
    f = fires[fires["fire"] & fires["is_forest"] & (fires["date"] >= start) & (fires["date"] <= end)].copy()
    f["season"] = season_of(f["date"], end_month)
    f["month"] = f["date"].dt.month
    return f[["cell_id", "date", "season", "month"]]


def history(f: pd.DataFrame, cell_district: pd.Series, seasons: list[int], partial: list[int], repeat_min: int) -> dict:
    f = f.assign(district=f["cell_id"].map(cell_district))
    if f["district"].isna().any():
        raise ValueError("some fire cells have no district")
    per_cell = f.groupby("cell_id")["season"].nunique()
    repeat = per_cell[per_cell >= repeat_min]
    return {
        "unit": "forest fire cell-days",
        "seasons": seasons,
        "partial_seasons": partial,
        "by_season": {str(s): int(n) for s, n in f.groupby("season").size().reindex(seasons, fill_value=0).items()},
        "by_season_month": {f"{s}-{m:02d}": int(n) for (s, m), n in f.groupby(["season", "month"]).size().items()},
        "by_district_season": {d: {str(s): int(n) for s, n in g.groupby("season").size().reindex(seasons, fill_value=0).items()}
                               for d, g in f.groupby("district")},
        "repeat_min_seasons": repeat_min,
        "repeat_cells": int(len(repeat)),
        "total": int(len(f)),
    }


def read_villages(osm_file: str, place_types: list[str], polygon, bounds) -> list[dict]:
    """Named place nodes of the given types inside the region polygon."""
    import osmium
    from shapely import contains_xy
    west, south, east, north = bounds
    rows = []
    for o in osmium.FileProcessor(osm_file, osmium.osm.NODE).with_filter(osmium.filter.KeyFilter("place")):
        kind = o.tags.get("place")
        name = o.tags.get("name")
        if kind in place_types and name and west <= o.lon <= east and south <= o.lat <= north:
            rows.append((name, kind, round(o.lon, 5), round(o.lat, 5)))
    if not rows:
        return []
    arr = np.array([(r[2], r[3]) for r in rows])
    inside = contains_xy(polygon, arr[:, 0], arr[:, 1])
    return [{"name": r[0], "type": r[1], "lon": r[2], "lat": r[3]} for r, k in zip(rows, inside) if k]


def build(cfg: dict) -> dict:
    web, lab, tb = cfg["web"], cfg["labels"], cfg["table"]
    base = cfg["output_dir"]
    out_dir = web["output_dir"]
    os.makedirs(out_dir, exist_ok=True)
    start, end = pd.Timestamp(lab["label_start_date"]), pd.Timestamp(lab["label_end_date"])
    end_month = tb["season_end_month"]

    grid = pd.read_parquet(os.path.join(base, "grid.parquet"), columns=["cell_id", "x", "y", "is_forest"])
    dist = pd.read_parquet(os.path.join(base, "districts.parquet"), columns=["cell_id", "district", "division"])
    cell_district = dist.set_index("cell_id")["district"]

    # districts
    dc = cfg["districts"]
    names = [n for v in dc["divisions"].values() for n in v]
    d = gpd.read_file(dc["source_file"])
    d = d[d["shapeName"].isin(names)][["shapeName", "geometry"]].rename(columns={"shapeName": "district"})
    d["division"] = d["district"].map({n: k for k, v in dc["divisions"].items() for n in v})
    d["geometry"] = d.to_crs(cfg["grid"]["crs"]).simplify(web["district_simplify_m"]).to_crs("EPSG:4326")
    gj = json.loads(d.to_json(drop_id=True))
    for feat in gj["features"]:
        feat["geometry"] = _round_geom(feat["geometry"])
    with open(os.path.join(out_dir, "districts.geojson"), "w", encoding="utf-8") as fh:
        json.dump(gj, fh, separators=(",", ":"))

    # fire history
    fires = pd.read_parquet(os.path.join(base, "fire_cell_days.parquet"))
    f = fire_days(fires, start, end, end_month)
    seasons = sorted(int(s) for s in f["season"].unique())
    first_full = int(season_of(pd.DatetimeIndex([start]), end_month)[0])
    partial = [first_full] if start.month != tb["season_months"][0] else []
    hist = history(f, cell_district, seasons, partial, web["repeat_fire_min_seasons"])
    write_json(out_dir, "history.json", hist)

    counts = f.groupby(["cell_id", "season"]).size().unstack(fill_value=0).reindex(columns=seasons, fill_value=0)
    g = grid.set_index("cell_id").loc[counts.index]
    sq = cell_squares(g["x"].to_numpy(), g["y"].to_numpy(), cfg["grid"]["cell_size_m"], cfg["grid"]["crs"])
    districts_list = sorted(names)
    di = {n: i for i, n in enumerate(districts_list)}
    cells = [[int(cid), di[cell_district[cid]], sq[i].reshape(-1).tolist(), counts.loc[cid].astype(int).tolist()]
             for i, cid in enumerate(counts.index)]
    write_json(out_dir, "cells.json", {"seasons": seasons, "districts": districts_list,
                                       "format": "[cell_id, district index, [lon,lat x4: SW SE NE NW], fire days per season]",
                                       "cells": cells})

    # latest detections
    det = pd.read_parquet(os.path.join(base, "detections.parquet"))
    lo = end - pd.Timedelta(days=web["recent_detection_days"] - 1)
    det = det[det["kept"] & (det["date"] >= lo) & (det["date"] <= end)]
    write_json(out_dir, "detections.json", {
        "from": str(lo.date()), "to": str(end.date()),
        "note": "Latest detections in the downloaded FIRMS archive; not live.",
        "detections": [{"lon": round(float(r.longitude), 5), "lat": round(float(r.latitude), 5), "date": str(r.date.date()),
                        "time_utc": f"{int(r.acq_time):04d}", "satellite": r.sensor, "confidence": str(r.confidence),
                        "frp_mw": round(float(r.frp), 1), "forest": bool(r.is_forest)} for r in det.itertuples()],
    })

    # villages
    poly = region_polygon(cfg).iloc[0]
    villages = read_villages(cfg["static"]["osm_file"], web["village_place_types"], poly, poly.bounds)
    write_json(out_dir, "villages.json", {"source": "OpenStreetMap", "villages": villages})

    # meta
    wfiles = sorted(glob.glob(os.path.join(base, "weather_daily", "*.parquet")))
    weather_last = str(pd.read_parquet(wfiles[-1], columns=["date"])["date"].max().date()) if wfiles else None
    models = sorted(glob.glob(os.path.join(base, "models", "v*")))
    meta = {"region": cfg["region"]["name"], "built_at": datetime.now().isoformat(timespec="seconds"),
            "labels_from": str(start.date()), "labels_to": str(end.date()), "weather_to": weather_last,
            "detections_from": str(lo.date()), "detections_to": str(end.date()),
            "model_version": os.path.basename(models[-1]) if models else None,
            "forest_cells": int(grid["is_forest"].sum()), "burned_cells": len(cells),
            "live_detections": False}
    write_json(out_dir, "meta.json", meta)
    return {**meta, "fire_cell_days": hist["total"], "repeat_cells": hist["repeat_cells"],
            "detections": int(len(det)), "villages": len(villages), "districts": len(gj["features"])}


def _round_geom(g: dict) -> dict:
    def r(c):
        return [round(c[0], 5), round(c[1], 5)] if isinstance(c[0], float) else [r(x) for x in c]
    return {"type": g["type"], "coordinates": r(g["coordinates"])}


if __name__ == "__main__":
    cfg = load_config(sys.argv[1])
    print(yaml.safe_dump(build(cfg), sort_keys=False))
    for n in FILES:
        p = os.path.join(cfg["web"]["output_dir"], n)
        print(f"{n:18s} {os.path.getsize(p) / 1e6:6.2f} MB")
