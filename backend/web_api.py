"""Website API (docs/WEBSITE.md, section 4.2). Mounted under /api/v1 by main.py.

Reads the map-ready files made by integration/publish_web.py and stores field reports in SQLite.
It never reads raw data and never runs the model.

Paths come from the region config (`web:` section). For tests they can be overridden with the
environment variables AGNIMARG_WEB_DIR, AGNIMARG_WEB_DB and AGNIMARG_UPLOADS_DIR.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import yaml
from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

import audit
import auth
import geo_db
import registry
import reports

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
IST = timezone(timedelta(hours=5, minutes=30))
LAYERS = {"districts": "districts.geojson", "cells": "cells.json", "detections": "detections.json",
          "villages": "villages.json", "history": "history.json", "meta": "meta.json", "risk": "risk.json"}
PHOTO_TYPES = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png"}
STALE_AFTER_DAYS = 7
CITIZEN_REPORTS_PER_DAY = 5

router = APIRouter(prefix="/api/v1")


def settings() -> dict:
    """Read on every request, so a changed config or test override takes effect at once."""
    path = os.environ.get("AGNIMARG_CONFIG", os.path.join(ROOT, "config", "uttarakhand.yaml"))
    with open(path, encoding="utf-8") as f:
        web = yaml.safe_load(f)["web"]

    def p(env, key):
        v = os.environ.get(env) or web[key]
        return v if os.path.isabs(v) else os.path.join(ROOT, v)

    sample = os.environ.get("AGNIMARG_SAMPLE_DIR") or web.get("sample_dir", "data/sample/uttarakhand")
    return {**web, "sample_dir": sample if os.path.isabs(sample) else os.path.join(ROOT, sample),
            "output_dir": p("AGNIMARG_WEB_DIR", "output_dir"), "database": p("AGNIMARG_WEB_DB", "database"),
            "uploads_dir": p("AGNIMARG_UPLOADS_DIR", "uploads_dir")}


def _using_sample() -> bool:
    """True on a fresh clone: no real published data, but the synthetic sample is present.
    Decided by meta.json so real and sample files are never mixed."""
    s = settings()
    return (not os.path.exists(os.path.join(s["output_dir"], LAYERS["meta"]))
            and os.path.exists(os.path.join(s["sample_dir"], LAYERS["meta"])))


def _published(name: str) -> str:
    s = settings()
    path = os.path.join(s["sample_dir"] if _using_sample() else s["output_dir"], LAYERS[name])
    if not os.path.exists(path):
        raise HTTPException(503, f"{LAYERS[name]} is not published yet. Run: python -m integration.publish_web config/uttarakhand.yaml")
    return path


def _load(name: str):
    with open(_published(name), encoding="utf-8") as f:
        return json.load(f)


def _identity(authorization: str | None) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Please sign in.")
    who = auth.verify_token(authorization.removeprefix("Bearer "))
    if not who:
        raise HTTPException(401, "Your session has ended. Please sign in again.")
    return who


# ---------------------------------------------------------------- point in district

def _inside_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _inside_polygon(x, y, rings) -> bool:
    return _inside_ring(x, y, rings[0]) and not any(_inside_ring(x, y, h) for h in rings[1:])


def district_at(lon: float, lat: float, districts_geojson: dict) -> str | None:
    """The district containing the point, or None if it is outside every district of the region."""
    for f in districts_geojson["features"]:
        g = f["geometry"]
        polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        if any(_inside_polygon(lon, lat, rings) for rings in polys):
            return f["properties"]["district"]
    return None


# ---------------------------------------------------------------- read-only routes

@router.get("/meta")
def meta():
    m = _load("meta")
    today = datetime.now(IST).date()
    labels_age = (today - datetime.fromisoformat(m["labels_to"]).date()).days
    warnings = []
    if _using_sample():
        warnings.append("SAMPLE DATA: these maps are synthetic and do not show real fires. "
                        "Run python -m integration.publish_web config/uttarakhand.yaml to publish real data.")
    if not m.get("live_detections"):
        warnings.append(f"Satellite detections are not live: the newest are from {m['detections_to']}. "
                        "Add a NASA FIRMS key to get live detections.")
    if labels_age > STALE_AFTER_DAYS:
        warnings.append(f"Fire data is {labels_age} days old (up to {m['labels_to']}).")
    if auth.USING_DEFAULT_AUTH_SECRET:
        warnings.append("Demo sign-in is in use. Fine on this computer; replace it before the site is put online.")
    return {**m, "labels_age_days": labels_age, "warnings": warnings}


@router.get("/layers/{name}")
def layer(name: str):
    if name not in LAYERS or name in ("meta", "history", "risk"):
        raise HTTPException(404, "Unknown layer.")
    return FileResponse(_published(name), media_type="application/json")


@router.get("/history")
def history(district: str | None = None):
    h = _load("history")
    if district is None:
        return h
    if district not in h["by_district_season"]:
        raise HTTPException(404, "Unknown district, or no fires recorded there.")
    return {"district": district, "unit": h["unit"], "seasons": h["seasons"], "partial_seasons": h["partial_seasons"],
            "by_season": h["by_district_season"][district]}


# ---------------------------------------------------------------- regions (state -> district)

def _ready_region(code: str) -> dict:
    r = registry.get(code)
    if r is None:
        raise HTTPException(404, "Unknown region.")
    if r["status"] != "ready":
        raise HTTPException(409, f"{r['name']} is {r['status']}: its data has not been loaded yet.")
    return r


@router.get("/regions")
def list_regions():
    return {"regions": [{k: r[k] for k in ("code", "name", "iso", "status")} for r in registry.regions()]}


@router.get("/regions/{code}/districts")
def region_districts(code: str):
    r = _ready_region(code)
    gj = _load("districts")
    items = sorted(({"name": f["properties"]["district"], "division": f["properties"].get("division")} for f in gj["features"]),
                   key=lambda d: d["name"])
    return {"region": r["code"], "districts": items}


@router.get("/regions/{code}/locate")
def region_locate(code: str, lat: float, lon: float):
    """Which district is this point in? Uses PostGIS when a database is configured, else the published outlines."""
    _ready_region(code)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(422, "Latitude or longitude out of range.")
    name = geo_db.district_at(code, lon, lat) if geo_db.available() else district_at(lon, lat, _load("districts"))
    if name is None:
        raise HTTPException(404, "That point is outside the districts of this region.")
    return {"region": code, "district": name, "engine": "postgis" if geo_db.available() else "python"}


# ---------------------------------------------------------------- forecast and patrol list

def _risk_doc() -> dict:
    doc = _load("risk")
    today = datetime.now(IST).date()
    age = (today - datetime.fromisoformat(doc["date"]).date()).days
    warnings = []
    if _using_sample():
        warnings.append("SAMPLE DATA: this risk map is synthetic.")
    if not doc.get("live"):
        warnings.append("Not a live forecast: " + doc["source"] + ".")
    elif age > STALE_AFTER_DAYS:
        warnings.append(f"The forecast is {age} days old.")
    return {**doc, "age_days": age, "warnings": warnings}


@router.get("/forecast")
def forecast(district: str | None = None):
    """The published risk map: probability of a fire per 1 km forest cell for one date."""
    doc = _risk_doc()
    if district is not None:
        if district not in doc["districts"]:
            raise HTTPException(404, "Unknown district.")
        i = doc["districts"].index(district)
        doc = {**doc, "cells": [c for c in doc["cells"] if c[1] == i]}
    return doc


def _band(p: float) -> str:
    """Plain-language band for a daily fire chance per 1 km cell (thresholds in percent, see ml/calibration.bands)."""
    names, edges = ["very low", "low", "moderate", "high", "very high"], (0.5, 1, 2, 5)
    return names[sum(p * 100 >= e for e in edges)]


@router.get("/patrol")
def patrol(district: str | None = None, top: int = 20):
    """Ranked "patrol here first" list: the highest-risk cells, optionally within one district."""
    if not 1 <= top <= 500:
        raise HTTPException(422, "top must be between 1 and 500.")
    doc = _risk_doc()
    cells = doc["cells"]
    if district is not None:
        if district not in doc["districts"]:
            raise HTTPException(404, "Unknown district.")
        i = doc["districts"].index(district)
        cells = [c for c in cells if c[1] == i]
    ranked = sorted(cells, key=lambda c: (-c[4], c[0]))[:top]
    return {"date": doc["date"], "model_version": doc["model_version"], "live": doc["live"], "limits": doc["limits"],
            "warnings": doc["warnings"], "district": district,
            "cells": [{"rank": r + 1, "cell_id": c[0], "district": doc["districts"][c[1]], "lon": c[2], "lat": c[3],
                       "probability": c[4], "band": _band(c[4])} for r, c in enumerate(ranked)]}


# ---------------------------------------------------------------- field reports

@router.get("/reports")
def list_reports(district: str | None = None, days: int | None = None, authorization: str | None = Header(default=None)):
    who = _identity(authorization)
    since = (datetime.now().timestamp() - days * 86400) if days else None
    rows = reports.list_reports(settings()["database"], district, since)
    if who["role"] == "citizen":                 # citizens see only the reports they sent
        rows = [r for r in rows if r["reporter"] == who["username"]]
    for r in rows:
        r["photo_url"] = f"/api/v1/reports/{r['id']}/photo" if r.pop("photo_file") else None
    return {"reports": rows}


@router.post("/reports")
async def add_report(
    lat: float = Form(...), lon: float = Form(...), fire_time: str = Form(...), size_class: str = Form(...),
    note: str = Form(""), detection_ref: str | None = Form(None), detection_verdict: str | None = Form(None),
    photo: UploadFile | None = File(None), authorization: str | None = Header(default=None),
):
    who = _identity(authorization)
    if who["role"] not in auth.CAN_REPORT | {"citizen"}:
        raise HTTPException(403, "Your account can view reports but not send them.")
    s = settings()
    if who["role"] == "citizen":
        sent = [r for r in reports.list_reports(s["database"], since=datetime.now().timestamp() - 86400, limit=1000)
                if r["reporter"] == who["username"]]
        if len(sent) >= CITIZEN_REPORTS_PER_DAY:
            raise HTTPException(429, f"You can send at most {CITIZEN_REPORTS_PER_DAY} reports a day.")

    district = district_at(lon, lat, _load("districts"))
    if district is None:
        raise HTTPException(422, "That location is outside Uttarakhand.")
    try:
        t = datetime.fromisoformat(fire_time)
    except ValueError:
        raise HTTPException(422, "Time must look like 2026-04-15T14:30.")
    t = t.replace(tzinfo=IST) if t.tzinfo is None else t.astimezone(IST)
    now = datetime.now(IST)
    if t > now + timedelta(minutes=10):
        raise HTTPException(422, "The fire time is in the future.")
    if t < now - timedelta(days=s["report_max_age_days"]):
        raise HTTPException(422, f"Reports can describe fires up to {s['report_max_age_days']} days ago.")
    if size_class not in reports.SIZES:
        raise HTTPException(422, f"Size must be one of: {', '.join(reports.SIZES)}.")
    if (detection_ref is None) != (detection_verdict is None) or (detection_verdict and detection_verdict not in reports.VERDICTS):
        raise HTTPException(422, "A satellite detection needs a verdict: confirmed or not a fire.")
    if len(note) > 2000:
        raise HTTPException(422, "The note is too long (at most 2000 characters).")

    photo_file = None
    if photo is not None and photo.filename:
        data = await photo.read(s["photo_max_mb"] * 1024 * 1024 + 1)
        if len(data) > s["photo_max_mb"] * 1024 * 1024:
            raise HTTPException(413, f"The photo is larger than {s['photo_max_mb']} MB.")
        ext = next((e for magic, e in PHOTO_TYPES.items() if data.startswith(magic)), None)
        if ext is None:
            raise HTTPException(415, "The photo must be a JPEG or PNG image.")
        os.makedirs(s["uploads_dir"], exist_ok=True)
        photo_file = uuid.uuid4().hex + ext            # the user's file name is never used
        with open(os.path.join(s["uploads_dir"], photo_file), "wb") as f:
            f.write(data)

    rid = reports.add(s["database"], reporter=who["username"], role=who["role"], fire_time=t.isoformat(timespec="minutes"),
                      lat=round(lat, 6), lon=round(lon, 6), district=district, size_class=size_class,
                      detection_ref=detection_ref, detection_verdict=detection_verdict, note=note, photo_file=photo_file)
    audit.record("field_report_added", actor=who["username"], details={"report_id": rid, "district": district,
                                                                       "detection_ref": detection_ref, "photo": bool(photo_file)})
    return {"id": rid, "district": district}


class Review(BaseModel):
    status: str
    note: str = ""


@router.post("/reports/{report_id}/review")
def review_report(report_id: int, body: Review, authorization: str | None = Header(default=None)):
    who = _identity(authorization)
    if who["role"] not in auth.CAN_REVIEW:
        raise HTTPException(403, "Only officials can review reports.")
    if body.status not in reports.REVIEW_STATUSES:
        raise HTTPException(422, f"Status must be one of: {', '.join(reports.REVIEW_STATUSES)}.")
    if not reports.review(settings()["database"], report_id, body.status, who["username"], body.note[:2000]):
        raise HTTPException(404, "No such report.")
    audit.record("field_report_reviewed", actor=who["username"], details={"report_id": report_id, "status": body.status})
    return {"id": report_id, "status": body.status}


@router.get("/reports/{report_id}/photo")
def report_photo(report_id: int, authorization: str | None = Header(default=None)):
    who = _identity(authorization)
    s = settings()
    r = reports.get(s["database"], report_id)
    if r and who["role"] == "citizen" and r["reporter"] != who["username"]:
        r = None                                  # a citizen cannot see other people's photos
    if not r or not r["photo_file"]:
        raise HTTPException(404, "No photo for this report.")
    path = os.path.join(s["uploads_dir"], os.path.basename(r["photo_file"]))
    if not os.path.exists(path):
        raise HTTPException(404, "The photo file is missing.")
    return FileResponse(path, media_type="image/png" if path.endswith(".png") else "image/jpeg")
