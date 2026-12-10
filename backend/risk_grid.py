"""Reads the published `risk.json` (integration/publish_risk.py) and answers "how risky is this point?".

Used by SENTINEL to size threat cones from the ML model instead of the FWI-style heuristic.
Rules, so a wrong map is never used silently:
- Only the REAL published file is read, never the synthetic sample.
- A BACKTEST file (live=false) is ignored unless AGNIMARG_ALLOW_BACKTEST_RISK=1.
- A live file older than MAX_AGE_DAYS is ignored.
- A point farther than MAX_DISTANCE_KM from any scored cell gets no ML risk.
Whenever None is returned, the caller falls back to the heuristic and labels it so.
"""
import json
import math
import os
from datetime import date, datetime

import numpy as np

import web_api

MAX_AGE_DAYS = 3
MAX_DISTANCE_KM = 1.5
_cache: dict = {"key": None, "doc": None, "arrays": None}


def _risk_path() -> str:
    return os.path.join(web_api.settings()["output_dir"], web_api.LAYERS["risk"])


def load_document(path: str | None = None) -> dict | None:
    path = path or _risk_path()
    if not os.path.exists(path):
        return None
    key = (path, os.path.getmtime(path))
    if _cache["key"] != key:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        arr = np.array([[c[2], c[3], c[4]] for c in doc["cells"]], dtype=np.float64).reshape(-1, 3)
        _cache.update(key=key, doc=doc, arrays=(arr[:, 0], arr[:, 1], arr[:, 2], np.sort(arr[:, 2])))
    return _cache["doc"]


def usable(doc: dict, today: date | None = None) -> bool:
    if not doc or not doc.get("cells"):
        return False
    if not doc.get("live"):
        return os.environ.get("AGNIMARG_ALLOW_BACKTEST_RISK") == "1"
    age = ((today or date.today()) - datetime.fromisoformat(doc["date"]).date()).days
    return 0 <= age <= MAX_AGE_DAYS


def lookup(lat: float, lon: float) -> dict | None:
    """Nearest scored cell: {probability, percentile (0-1), distance_km} or None."""
    doc = load_document()
    if not usable(doc):
        return None
    lons, lats, probs, sorted_probs = _cache["arrays"]
    dx = (lons - lon) * math.cos(math.radians(lat)) * 111.32
    dy = (lats - lat) * 110.57
    d = np.hypot(dx, dy)
    i = int(np.argmin(d))
    if d[i] > MAX_DISTANCE_KM:
        return None
    p = float(probs[i])
    pct = float(np.searchsorted(sorted_probs, p, side="right") / len(sorted_probs))
    return {"probability": p, "percentile": pct, "distance_km": round(float(d[i]), 2),
            "date": doc["date"], "model_version": doc["model_version"]}


def risk_for_hotspots(hotspots: list) -> dict | None:
    """One cone-sizing risk for a set of hotspots: the highest-percentile cell among them.
    None unless every hotspot has a usable ML risk (no half-ML, half-heuristic mixes)."""
    if not hotspots:
        return None
    found = [lookup(h["lat"], h["lon"]) for h in hotspots]
    if any(f is None for f in found):
        return None
    worst = max(found, key=lambda f: f["percentile"])
    return {"risk_score": round(worst["percentile"], 3), "probability": worst["probability"],
            "model_version": worst["model_version"], "date": worst["date"]}
