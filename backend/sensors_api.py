"""Phase 7 endpoints: register devices (officials), receive readings (devices), list device health (officials)."""
from __future__ import annotations

import re

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

import audit
import incident_store
import incidents
import sensors
import web_api
import incidents_api as ia

router = APIRouter(prefix="/api/v1")


class DeviceBody(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{3,40}$")
    name: str = Field(min_length=1, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


@router.post("/regions/{region}/devices", status_code=201)
def register_device(region: str, body: DeviceBody, authorization: str | None = Header(default=None)):
    who = ia._official(authorization)
    web_api._ready_region(region)
    try:
        key = sensors.register(ia._db(), body.id, body.name, region, body.lat, body.lon, who["username"])
    except sensors.BadReading as e:
        raise HTTPException(409, str(e))
    audit.record("device_registered", actor=who["username"], details={"device": body.id, "region": region})
    return {"id": body.id, "key": key, "note": "Save this key now. It is shown only once."}


@router.get("/regions/{region}/devices")
def devices(region: str, authorization: str | None = Header(default=None)):
    ia._official(authorization)
    web_api._ready_region(region)
    return {"devices": sensors.list_devices(ia._db(), region)}


@router.delete("/devices/{device_id}")
def deactivate_device(device_id: str, authorization: str | None = Header(default=None)):
    who = ia._official(authorization)
    if not sensors.deactivate(ia._db(), device_id):
        raise HTTPException(404, "No such device.")
    audit.record("device_deactivated", actor=who["username"], details={"device": device_id})
    return {"id": device_id, "active": False}


class ReadingBody(BaseModel):
    ts: float
    temp_c: float | None = None
    humidity_pct: float | None = None
    smoke_ppm: float | None = None


@router.post("/sensors/readings", status_code=202)
def post_reading(body: ReadingBody, x_device_id: str | None = Header(default=None), x_device_key: str | None = Header(default=None)):
    """Devices authenticate with X-Device-Id and X-Device-Key headers. A fire-like reading becomes a detection for officer review."""
    dev = sensors.authenticate(ia._db(), x_device_id or "", x_device_key or "")
    if dev is None:
        raise HTTPException(401, "Unknown device or wrong key.")
    try:
        r = sensors.validate(body.model_dump())
    except sensors.BadReading as e:
        raise HTTPException(422, str(e))
    state = sensors.store_reading(ia._db(), dev["id"], r)
    if state == "too_fast":
        raise HTTPException(429, f"Send at most one reading every {sensors.MIN_INTERVAL_S} seconds.")
    trigger = state == "stored" and sensors.is_fire_signal(r)
    if trigger:
        try:
            district = web_api.district_at(dev["lon"], dev["lat"], web_api._load("districts"))
        except HTTPException:
            district = None
        det = {"lat": dev["lat"], "lon": dev["lon"], "ts": r["ts"], "satellite": f"sensor:{dev['id']}", "frp_mw": None,
               "confidence": "n", "in_forest": True, "district": district}
        res = incidents.ingest([det], incident_store.open_incidents(ia._db(), dev["region"]), dev["region"])
        incident_store.save_many(ia._db(), res["changed"])
        audit.record("sensor_trigger", actor=f"device:{dev['id']}", details={"temp_c": r["temp_c"], "smoke_ppm": r["smoke_ppm"], "incident_created": res["created"]})
    return {"status": state, "fire_signal": trigger}
