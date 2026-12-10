"""Phase 2 endpoints: incidents (satellite detections turned into things officers act on) and the 7-day danger forecast."""
from __future__ import annotations

import os
import time

import numpy as np
import requests
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

import audit
import auth
import danger
import exposure
import firms
import incident_store
import incidents
import weather
import web_api

router = APIRouter(prefix="/api/v1")
DANGER_TTL = 3 * 3600
_danger_cache: dict[str, tuple[float, dict]] = {}


def _db() -> str:
    return web_api.settings()["database"]


def _official(authorization):
    who = web_api._identity(authorization)
    if who["role"] not in auth.CAN_REVIEW:
        raise HTTPException(403, "Only officials can do this.")
    return who


class Detection(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    ts: float
    satellite: str = "unknown"
    frp_mw: float | None = Field(default=None, ge=0)
    confidence: str | None = None
    in_forest: bool = False


class IngestBody(BaseModel):
    detections: list[Detection] = Field(max_length=5000)


def _tag(dets: list[dict], doc_cells: dict) -> list[dict]:
    """Mark each detection in_forest / district using the nearest published forest cell (within 0.8 km)."""
    cells = doc_cells["cells"]
    if not cells or not dets:
        return dets
    cl = np.array([[c[2][0::2], c[2][1::2]] for c in cells])          # (n, 2, 4)
    lon_c, lat_c = cl[:, 0].mean(1), cl[:, 1].mean(1)
    names = doc_cells["districts"]
    for d in dets:
        km_x = (lon_c - d["lon"]) * 111.32 * np.cos(np.radians(d["lat"]))
        km_y = (lat_c - d["lat"]) * 110.57
        dist = np.hypot(km_x, km_y)
        j = int(dist.argmin())
        d["in_forest"] = bool(dist[j] <= 0.8)
        d["district"] = names[cells[j][1]] if d["in_forest"] else None
    return dets


def _apply(region: str, dets: list[dict], who: str) -> dict:
    web_api._ready_region(region)
    tagged = _tag(dets, web_api._load("cells"))
    res = incidents.ingest(tagged, incident_store.open_incidents(_db(), region), region)
    incident_store.save_many(_db(), res["changed"])
    audit.record("incidents_ingested", actor=who, details={"region": region, "received": len(dets), "created": res["created"],
                                                          "dropped_non_forest": res["dropped_non_forest"], "duplicates": res["duplicates"]})
    return {k: res[k] for k in ("created", "dropped_non_forest", "duplicates")} | {"changed": len(res["changed"])}


@router.post("/regions/{region}/incidents/ingest")
def ingest(region: str, body: IngestBody, authorization: str | None = Header(default=None)):
    """Officials push detections (e.g. from a state's own feed). Forest membership is decided by the server, not the caller."""
    who = _official(authorization)
    return _apply(region, [d.model_dump() for d in body.detections], who["username"])


@router.post("/regions/{region}/incidents/refresh")
def refresh(region: str, authorization: str | None = Header(default=None)):
    """Pull the last day of NASA FIRMS VIIRS detections over the region and update incidents. Needs AGNIMARG_FIRMS_MAP_KEY."""
    who = _official(authorization)
    if not os.environ.get("AGNIMARG_FIRMS_MAP_KEY"):
        raise HTTPException(503, "No FIRMS key configured (free: firms.modaps.eosdis.nasa.gov/api/map_key). Set AGNIMARG_FIRMS_MAP_KEY.")
    cells = web_api._load("cells")["cells"]
    lons = [x for c in cells for x in c[2][0::2]]
    lats = [x for c in cells for x in c[2][1::2]]
    key = os.environ["AGNIMARG_FIRMS_MAP_KEY"]
    url = f"{firms.FIRMS_BASE_URL}/{key}/{firms.SOURCE}/{min(lons)},{min(lats)},{max(lons)},{max(lats)}/1"
    try:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
    except requests.RequestException:
        raise HTTPException(502, "Could not reach NASA FIRMS.")
    return _apply(region, firms.parse_nrt_csv(r.text), who["username"])


def _public(i: dict) -> dict:
    return {"id": i["id"], "status": i["status"], "district": i["district"], "lat": round(i["lat"], 4), "lon": round(i["lon"], 4),
            "first_seen": i["first_seen"], "last_seen": i["last_seen"], "n_detections": i["n_detections"], "max_frp_mw": i["max_frp"]}


@router.get("/regions/{region}/incidents")
def list_incidents(region: str, status: str | None = None, district: str | None = None):
    """Public list: only verified, contained and closed incidents are shown to citizens, never raw unreviewed detections."""
    web_api._ready_region(region)
    if status and status not in incidents.TRANSITIONS:
        raise HTTPException(422, "Unknown status.")
    items = [i for i in incident_store.list_incidents(_db(), region, status, district) if i["status"] in ("verified", "contained", "closed")]
    return {"incidents": [_public(i) for i in items]}


@router.get("/regions/{region}/incidents/queue")
def review_queue(region: str, authorization: str | None = Header(default=None)):
    """Officials: everything not yet reviewed, newest first."""
    _official(authorization)
    web_api._ready_region(region)
    return {"incidents": [_public(i) | {"response_minutes": incidents.response_minutes(i)}
                          for i in incident_store.list_incidents(_db(), region, "new")]}


@router.get("/incidents/{incident_id}")
def incident_detail(incident_id: str, authorization: str | None = Header(default=None)):
    inc = incident_store.get(_db(), incident_id)
    official = False
    if authorization:
        official = web_api._identity(authorization)["role"] in auth.CAN_REVIEW
    if inc is None or (inc["status"] in ("new", "dismissed") and not official):
        raise HTTPException(404, "No such incident.")
    out = _public(inc) | {"response_minutes": incidents.response_minutes(inc)}
    if official:
        out |= {"timeline": inc["timeline"], "detections": inc["detections"]}
    return out


class StatusBody(BaseModel):
    status: str
    note: str = Field(default="", max_length=500)


@router.post("/incidents/{incident_id}/status")
def set_status(incident_id: str, body: StatusBody, authorization: str | None = Header(default=None)):
    who = _official(authorization)
    inc = incident_store.get(_db(), incident_id)
    if inc is None:
        raise HTTPException(404, "No such incident.")
    try:
        incidents.transition(inc, body.status, who["username"], body.note)
    except ValueError as e:
        raise HTTPException(409, str(e))
    inc["updated_at"] = time.time()
    incident_store.save_many(_db(), [inc])
    audit.record("incident_status", actor=who["username"], details={"id": incident_id, "status": body.status})
    return {"id": incident_id, "status": inc["status"], "response_minutes": incidents.response_minutes(inc)}


def _optional_shelters() -> list[dict]:
    """shelters.json (verified shelters, same folder as the other published layers) if someone has provided it."""
    import json
    cfg = web_api.settings()
    path = os.path.join(cfg["sample_dir"] if web_api._using_sample() else cfg["output_dir"], "shelters.json")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)["shelters"]


@router.get("/incidents/{incident_id}/exposure")
def incident_exposure(incident_id: str, authorization: str | None = Header(default=None)):
    """Officials: villages in the downwind cones of this incident, with advice levels and nearest safe shelter candidate."""
    _official(authorization)
    inc = incident_store.get(_db(), incident_id)
    if inc is None:
        raise HTTPException(404, "No such incident.")
    w = weather.fetch_live_weather(inc["lat"], inc["lon"])
    places = web_api._load("villages")["villages"]
    shelters = [p | {"kind": p["type"]} for p in places if p["type"] in ("hospital", "school")]
    extra = _optional_shelters()
    risk = min(1.0, max(0.0, (inc["max_frp"] or 5.0) / 50.0 + 0.3))
    out = exposure.compute(inc["lat"], inc["lon"], w["wind_speed_kmh"], w["wind_direction_deg"], risk,
                           [p for p in places if p["type"] not in ("hospital", "school")], shelters + extra)
    warnings = []
    if web_api._using_sample():
        warnings.append("SAMPLE DATA: villages are synthetic.")
    if str(w["source"]).startswith("fallback"):
        warnings.append("Live weather unavailable: wind values are a fixed fallback, so the cones are indicative only.")
    return {"incident": _public(inc), "weather": {k: w.get(k) for k in ("source", "wind_speed_kmh", "wind_direction_deg")},
            "risk_input": round(risk, 2), "warnings": warnings} | out


# ---------------------------------------------------------------- 7-day danger
def _centroid(feature: dict) -> tuple[float, float]:
    g = feature["geometry"]
    ring = g["coordinates"][0] if g["type"] == "Polygon" else g["coordinates"][0][0]
    return sum(p[1] for p in ring) / len(ring), sum(p[0] for p in ring) / len(ring)


@router.get("/regions/{region}/danger")
def danger_forecast(region: str, district: str | None = None):
    """Fire weather danger for the next 7 days per district (weather index, not the ML model; see backend/danger.py)."""
    web_api._ready_region(region)
    feats = web_api._load("districts")["features"]
    if district:
        feats = [f for f in feats if f["properties"]["district"] == district]
        if not feats:
            raise HTTPException(404, "Unknown district.")
    out, errors = [], 0
    for f in feats:
        name = f["properties"]["district"]
        hit = _danger_cache.get(name)
        if hit and time.time() - hit[0] < DANGER_TTL:
            days = hit[1]
        else:
            try:
                days = danger.fetch(*_centroid(f))
            except (requests.RequestException, KeyError, ValueError):
                errors += 1
                continue
            _danger_cache[name] = (time.time(), days)
        out.append({"district": name, "days": days})
    if not out:
        raise HTTPException(503, "The weather service is unreachable right now.")
    warnings = ["SAMPLE DATA: district shapes are synthetic."] if web_api._using_sample() else []
    if errors:
        warnings.append(f"{errors} district(s) missing: weather service did not answer.")
    return {"region": region, "method": "weather index (backend/danger.py)", "districts": out, "warnings": warnings}
