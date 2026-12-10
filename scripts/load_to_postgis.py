"""Load a region's published files into PostgreSQL/PostGIS (Phase 1). Idempotent: safe to run again.

Usage (you run this; it writes to the database named by DATABASE_URL):
    set DATABASE_URL=postgresql+psycopg://agnimarg:agnimarg-local-only@localhost:5433/agnimarg
    python scripts/load_to_postgis.py uttarakhand            # real published files, else the synthetic sample
    python scripts/load_to_postgis.py uttarakhand --sample   # force the synthetic sample

The row builders below are pure functions (unit-tested without a database)."""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import registry  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def polygon_wkt(c: list[float]) -> str:
    """Cell corners [lon,lat x4: SW SE NE NW] -> closed polygon WKT."""
    if len(c) != 8:
        raise ValueError("a cell needs 4 corners (8 numbers)")
    pts = [(c[0], c[1]), (c[2], c[3]), (c[4], c[5]), (c[6], c[7])]
    pts.append(pts[0])
    return "POLYGON((" + ",".join(f"{x} {y}" for x, y in pts) + "))"


def centre_wkt(c: list[float]) -> str:
    return f"POINT({sum(c[0::2]) / 4} {sum(c[1::2]) / 4})"


def cell_rows(doc: dict, region_id: int, district_ids: dict[str, int]) -> list[dict]:
    names = doc["districts"]
    return [{"region": region_id, "cell": int(cid), "district": district_ids.get(names[di]), "poly": polygon_wkt(corners),
             "centre": centre_wkt(corners), "days": [int(x) for x in counts]} for cid, di, corners, counts in doc["cells"]]


def detection_rows(doc: dict, region_id: int) -> list[dict]:
    return [{"region": region_id, "day": d["date"], "time": d.get("time_utc"), "sat": d["satellite"], "conf": d.get("confidence"),
             "frp": d.get("frp_mw"), "forest": bool(d.get("forest")), "pt": f"POINT({d['lon']} {d['lat']})"} for d in doc["detections"]]


def village_rows(doc: dict, region_id: int) -> list[dict]:
    return [{"region": region_id, "name": v["name"], "kind": v["type"], "pt": f"POINT({v['lon']} {v['lat']})"} for v in doc["villages"]]


def risk_rows(doc: dict, run_id: int, district_ids: dict[str, int]) -> list[dict]:
    names = doc["districts"]
    return [{"run": run_id, "cell": int(c[0]), "district": district_ids.get(names[c[1]]), "p": float(c[4]),
             "pt": f"POINT({c[2]} {c[3]})"} for c in doc["cells"]]


def _read(folder: str, name: str):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load(code: str, folder: str, engine) -> dict:
    from sqlalchemy import text
    region = registry.get(code)
    if region is None:
        raise SystemExit(f"unknown region {code}")
    counts = {}
    with engine.begin() as c:
        rid = c.execute(text("""INSERT INTO regions (code, name, status) VALUES (:code, :name, 'ready')
                                ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, status = 'ready' RETURNING id"""),
                        {"code": code, "name": region["name"]}).scalar()
        gj = _read(folder, "districts.geojson")
        for f in gj["features"]:
            c.execute(text("""INSERT INTO admin_units (region_id, level, name, division, geom)
                              VALUES (:r, 'district', :n, :d, ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326)))
                              ON CONFLICT (region_id, level, name) DO UPDATE SET division = EXCLUDED.division, geom = EXCLUDED.geom"""),
                      {"r": rid, "n": f["properties"]["district"], "d": f["properties"].get("division"), "g": json.dumps(f["geometry"])})
        ids = {r.name: r.id for r in c.execute(text("SELECT id, name FROM admin_units WHERE region_id = :r AND level = 'district'"), {"r": rid})}
        counts["districts"] = len(ids)

        cells = _read(folder, "cells.json")
        if cells:
            rows = cell_rows(cells, rid, ids)
            c.execute(text("""INSERT INTO cells (region_id, cell_id, district_id, geom, centre, fire_days)
                              VALUES (:region, :cell, :district, ST_GeomFromText(:poly, 4326), ST_GeomFromText(:centre, 4326), :days)
                              ON CONFLICT (region_id, cell_id) DO UPDATE SET district_id = EXCLUDED.district_id,
                                geom = EXCLUDED.geom, centre = EXCLUDED.centre, fire_days = EXCLUDED.fire_days"""), rows)
            counts["cells"] = len(rows)
        det = _read(folder, "detections.json")
        if det:
            c.execute(text("DELETE FROM detections WHERE region_id = :r AND source = 'archive'"), {"r": rid})
            rows = detection_rows(det, rid)
            if rows:
                c.execute(text("""INSERT INTO detections (region_id, detected_on, time_utc, satellite, confidence, frp_mw, in_forest, geom)
                                  VALUES (:region, :day, :time, :sat, :conf, :frp, :forest, ST_GeomFromText(:pt, 4326))"""), rows)
            counts["detections"] = len(rows)
        vil = _read(folder, "villages.json")
        if vil:
            c.execute(text("DELETE FROM villages WHERE region_id = :r"), {"r": rid})
            rows = village_rows(vil, rid)
            if rows:
                c.execute(text("INSERT INTO villages (region_id, name, kind, geom) VALUES (:region, :name, :kind, ST_GeomFromText(:pt, 4326))"), rows)
            counts["villages"] = len(rows)
        risk = _read(folder, "risk.json")
        if risk:
            run = c.execute(text("""INSERT INTO risk_runs (region_id, forecast_date, model_version, live, source)
                                    VALUES (:r, :d, :m, :l, :s)
                                    ON CONFLICT (region_id, forecast_date, model_version, live) DO UPDATE SET source = EXCLUDED.source
                                    RETURNING id"""), {"r": rid, "d": risk["date"], "m": risk["model_version"], "l": bool(risk["live"]), "s": risk["source"]}).scalar()
            c.execute(text("DELETE FROM risk_cells WHERE run_id = :r"), {"r": run})
            rows = risk_rows(risk, run, ids)
            c.execute(text("""INSERT INTO risk_cells (run_id, cell_id, district_id, probability, centre)
                              VALUES (:run, :cell, :district, :p, ST_GeomFromText(:pt, 4326))"""), rows)
            counts["risk_cells"] = len(rows)
    return counts


def main(argv: list[str]) -> None:
    import settings
    from sqlalchemy import create_engine
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        raise SystemExit("usage: python scripts/load_to_postgis.py <region code> [--sample]")
    url = settings.load().database_url
    if not url:
        raise SystemExit("Set DATABASE_URL first.")
    import yaml
    cfg_path = registry.get(args[0]).get("config") if registry.get(args[0]) else None
    web = yaml.safe_load(open(os.path.join(ROOT, cfg_path), encoding="utf-8"))["web"] if cfg_path else {}
    real = os.path.join(ROOT, web.get("output_dir", f"data/web/{args[0]}"))
    sample = os.path.join(ROOT, web.get("sample_dir", f"data/sample/{args[0]}"))
    folder = sample if ("--sample" in argv or not os.path.exists(os.path.join(real, "meta.json"))) else real
    print("loading from", folder)
    print(load(args[0], folder, create_engine(url)))


if __name__ == "__main__":
    main(sys.argv[1:])
