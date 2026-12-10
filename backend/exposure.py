"""Who is in the path of an incident (Phase 4). Pure functions: villages in the downwind threat cones, advice level, and the
nearest shelter outside the cones. Distances are straight-line (km); road routing for a chosen village is /api/v1/evacuation/route.

Levels: inside the 1-hour cone "evacuate now", 3-hour "prepare to leave", 6-hour "stay alert". Shelters are CANDIDATES (schools,
hospitals) until someone verifies them; the response says so. The cones are a transparent wind-and-risk wedge from backend/sentinel.py,
not a fire-spread simulation, and the response says that too."""
from __future__ import annotations

from sentinel import generate_threat_cones
from exodus import _point_in_polygon
from incidents import km

LEVELS = [("1h", "evacuate now"), ("3h", "prepare to leave"), ("6h", "stay alert")]
LIMITS = ("Cones are a wind-and-risk wedge, not a fire-spread simulation.",
          "Distances are straight-line, not by road.",
          "Shelters are unverified candidates unless marked verified.")


def level_for(lat: float, lon: float, cones: dict) -> str | None:
    for key, text_ in LEVELS:                       # smallest cone first: the most urgent level wins
        if _point_in_polygon(lat, lon, cones[key]["polygon"]):
            return text_
    return None


def compute(lat: float, lon: float, wind_kmh: float, wind_from_deg: float, risk_score: float,
            villages: list[dict], shelters: list[dict], max_shelter_km: float = 40.0) -> dict:
    cones = generate_threat_cones({"lat": lat, "lon": lon}, wind_kmh, wind_from_deg, risk_score)
    safe = [s for s in shelters if level_for(s["lat"], s["lon"], cones) is None]
    affected = []
    for v in villages:
        lvl = level_for(v["lat"], v["lon"], cones)
        if lvl is None:
            continue
        near = sorted(((km(v["lat"], v["lon"], s["lat"], s["lon"]), s) for s in safe), key=lambda t: t[0])
        best = near[0] if near and near[0][0] <= max_shelter_km else None
        affected.append({"name": v["name"], "lat": v["lat"], "lon": v["lon"], "population": v.get("population"),
                         "km_from_fire": round(km(lat, lon, v["lat"], v["lon"]), 2), "level": lvl,
                         "nearest_safe_shelter": None if best is None else
                         {"name": best[1]["name"], "kind": best[1].get("kind"), "km": round(best[0], 2),
                          "verified": bool(best[1].get("verified", False))}})
    order = {t: i for i, (_, t) in enumerate(LEVELS)}
    affected.sort(key=lambda a: (order[a["level"]], a["km_from_fire"]))
    pop = {t: sum(a["population"] or 0 for a in affected if a["level"] == t) for _, t in LEVELS}
    return {"cones": {k: {"hours": c["hours"], "radius_km": c["radius_km"], "polygon": c["polygon"]} for k, c in cones.items()},
            "affected": affected, "counts": {t: sum(a["level"] == t for a in affected) for _, t in LEVELS},
            "population_known": pop, "population_note": "Population is counted only where the data has it.",
            "limits": list(LIMITS)}
