"""Write a tiny SYNTHETIC sample of the published website files to data/sample/uttarakhand/.

Purpose: a fresh clone (no satellite data, no model) can still start the website and show every
page working. Nothing here is real: district shapes are rough rectangles, fires and villages are
random. The API labels it "SAMPLE DATA" in a warning banner. Real files come from
`python -m integration.publish_web config/uttarakhand.yaml` and take priority automatically.

Usage:  python scripts/make_sample_web_data.py
"""
import json
import os
import random

OUT = os.path.join(os.path.dirname(__file__), "..", "data", "sample", "uttarakhand")
DISTRICTS = {  # name -> division (same names as config/uttarakhand.yaml)
    "Uttarkashi": "garhwal", "Chamoli": "garhwal", "Rudraprayag": "garhwal", "Tehri Garhwal": "garhwal",
    "Dehradun": "garhwal", "Garhwal": "garhwal", "Hardwar": "garhwal",
    "Pithoragarh": "kumaon", "Bageshwar": "kumaon", "Almora": "kumaon", "Champawat": "kumaon",
    "Nainital": "kumaon", "Udham Singh Nagar": "kumaon",
}
WEST, SOUTH, EAST, NORTH = 77.6, 28.7, 81.1, 31.5
COLS, ROWS = 5, 3
SEASONS = [2022, 2023, 2024, 2025, 2026]
CELL_DEG = 0.009  # about 1 km


def write(name, obj):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))


def main():
    rnd = random.Random(20261210)
    names = sorted(DISTRICTS)
    w, h = (EAST - WEST) / COLS, (NORTH - SOUTH) / ROWS
    boxes = {}
    feats = []
    for i, n in enumerate(names):
        c, r = i % COLS, i // COLS
        x0, y0 = WEST + c * w, SOUTH + r * h
        boxes[n] = (x0, y0, x0 + w, y0 + h)
        ring = [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h], [x0, y0]]
        feats.append({"type": "Feature", "properties": {"district": n, "division": DISTRICTS[n]},
                      "geometry": {"type": "Polygon", "coordinates": [ring]}})
    write("districts.geojson", {"type": "FeatureCollection", "features": feats})

    cells, by_district_season = [], {n: {str(s): 0 for s in SEASONS} for n in names}
    by_season = {str(s): 0 for s in SEASONS}
    repeat = 0
    for cid in range(1, 301):
        di = rnd.randrange(len(names))
        x0, y0, x1, y1 = boxes[names[di]]
        x = round(rnd.uniform(x0 + 0.05, x1 - 0.05), 4)
        y = round(rnd.uniform(y0 + 0.05, y1 - 0.05), 4)
        counts = [rnd.choice([0, 0, 1, 1, 2, 3]) for _ in SEASONS]
        if not any(counts):
            counts[rnd.randrange(len(SEASONS))] = 1
        repeat += sum(1 for c in counts if c > 0) >= 3
        for s, c in zip(SEASONS, counts):
            by_district_season[names[di]][str(s)] += c
            by_season[str(s)] += c
        cells.append([cid, di, [x, y, x + CELL_DEG, y, x + CELL_DEG, y + CELL_DEG, x, y + CELL_DEG], counts])
    write("cells.json", {"seasons": SEASONS, "districts": names, "sample": True,
                         "format": "[cell_id, district index, [lon,lat x4: SW SE NE NW], fire days per season]", "cells": cells})
    total = sum(by_season.values())
    write("history.json", {"unit": "forest fire cell-days (SAMPLE, synthetic)", "seasons": SEASONS, "partial_seasons": [],
                           "by_season": by_season, "by_season_month": {}, "by_district_season":
                           {d: v for d, v in by_district_season.items() if sum(v.values())},
                           "repeat_min_seasons": 3, "repeat_cells": repeat, "total": total})

    dets = []
    for _ in range(40):
        x0, y0, x1, y1 = boxes[rnd.choice(names)]
        dets.append({"lon": round(rnd.uniform(x0 + 0.05, x1 - 0.05), 5), "lat": round(rnd.uniform(y0 + 0.05, y1 - 0.05), 5),
                     "date": "2026-06-%02d" % rnd.randint(1, 28), "time_utc": "%04d" % rnd.choice([730, 830, 2030]),
                     "satellite": rnd.choice(["snpp", "noaa20"]), "confidence": rnd.choice(["n", "h"]),
                     "frp_mw": round(rnd.uniform(1, 40), 1), "forest": True})
    write("detections.json", {"from": "2026-06-01", "to": "2026-06-28", "note": "SAMPLE: synthetic, not real detections.", "detections": dets})

    vill = []
    for i in range(30):
        x0, y0, x1, y1 = boxes[names[i % len(names)]]
        vill.append({"name": f"Sample village {i + 1}", "type": "village",
                     "lon": round(rnd.uniform(x0 + 0.05, x1 - 0.05), 5), "lat": round(rnd.uniform(y0 + 0.05, y1 - 0.05), 5)})
    write("villages.json", {"source": "SAMPLE (synthetic)", "villages": vill})

    risk_cells = []
    for c in cells:
        di_, sw = c[1], c[2]
        risk_cells.append([c[0], di_, round(sw[0] + CELL_DEG / 2, 5), round(sw[1] + CELL_DEG / 2, 5),
                           round(min(0.1, 0.0005 + 0.01 * sum(c[3]) * rnd.random()), 5)])
    write("risk.json", {"date": "2026-06-28", "model_version": "SAMPLE", "live": False,
                        "source": "SAMPLE: synthetic numbers, not a model output", "limits": "Synthetic sample, not real risk.",
                        "districts": names, "built_at": "2026-12-10T00:00:00",
                        "format": "[cell_id, district index, lon, lat, probability of a fire on this date]", "cells": risk_cells})

    write("meta.json", {"region": "uttarakhand (SAMPLE DATA)", "built_at": "2026-12-10T00:00:00", "labels_from": "2022-04-01",
                        "labels_to": "2026-06-28", "weather_to": None, "detections_from": "2026-06-01", "detections_to": "2026-06-28",
                        "model_version": None, "forest_cells": 0, "burned_cells": len(cells), "live_detections": False, "sample": True})
    print(f"wrote sample files to {os.path.abspath(OUT)}")


if __name__ == "__main__":
    main()
