"""Field sensor contract (Phase 7, optional hardware). A device is registered by an official, gets a secret key (shown once, stored hashed),
and posts readings. A reading that looks like fire becomes a detection for the incident engine, so an officer reviews it like any other signal.

TRIGGER thresholds are placeholders to be set from real sensor tests; they are constants here on purpose so the rule is visible and reviewable."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

import store
from models import devices as D, sensor_readings as R

TRIGGER_TEMP_C = 60.0
TRIGGER_SMOKE_PPM = 300.0
MAX_FUTURE_S, MAX_AGE_S = 300, 24 * 3600
OFFLINE_AFTER_S = 30 * 60
MIN_INTERVAL_S = 5


class BadReading(ValueError):
    pass


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def register(path: str, device_id: str, name: str, region: str, lat: float, lon: float, by: str) -> str:
    """Returns the device key. It cannot be recovered later; register again or rotate if lost."""
    key = "dk_" + secrets.token_urlsafe(32)
    try:
        with store.engine_for(path).begin() as c:
            c.execute(insert(D).values(id=device_id, name=name, region=region, lat=lat, lon=lon, key_hash=_hash(key),
                                       created_by=by, created_at=time.time()))
    except IntegrityError:
        raise BadReading("A device with that id already exists.")
    return key


def authenticate(path: str, device_id: str, key: str) -> dict | None:
    with store.engine_for(path).connect() as c:
        d = c.execute(select(D).where(D.c.id == device_id)).first()
    ok = d is not None and d.active == 1 and hmac.compare_digest(_hash(key or "").encode(), d.key_hash.encode())
    if d is None:                                      # equalise timing for unknown ids
        hmac.compare_digest(_hash(key or "").encode(), b"0" * 64)
    return {"id": d.id, "region": d.region, "lat": d.lat, "lon": d.lon, "name": d.name} if ok else None


def validate(reading: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    ts = reading.get("ts")
    if not isinstance(ts, (int, float)) or ts > now + MAX_FUTURE_S or ts < now - MAX_AGE_S:
        raise BadReading("ts must be a recent epoch time (not in the future, not older than a day).")
    out = {"ts": float(ts)}
    for k, lo, hi in (("temp_c", -60, 150), ("humidity_pct", 0, 100), ("smoke_ppm", 0, 100000)):
        v = reading.get(k)
        if v is not None:
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
                raise BadReading(f"{k} must be a number between {lo} and {hi}.")
        out[k] = None if v is None else float(v)
    if all(out[k] is None for k in ("temp_c", "humidity_pct", "smoke_ppm")):
        raise BadReading("Send at least one of temp_c, humidity_pct, smoke_ppm.")
    return out


def is_fire_signal(r: dict) -> bool:
    return (r["temp_c"] is not None and r["temp_c"] >= TRIGGER_TEMP_C) or (r["smoke_ppm"] is not None and r["smoke_ppm"] >= TRIGGER_SMOKE_PPM)


def store_reading(path: str, device_id: str, r: dict, now: float | None = None) -> str:
    """Returns 'stored', 'duplicate' or 'too_fast'."""
    now = time.time() if now is None else now
    with store.engine_for(path).begin() as c:
        last = c.execute(select(R.c.received_at).where(R.c.device_id == device_id).order_by(R.c.received_at.desc()).limit(1)).scalar()
        if last is not None and now - last < MIN_INTERVAL_S:
            return "too_fast"
        try:
            with c.begin_nested():
                c.execute(insert(R).values(device_id=device_id, received_at=now, **r))
        except IntegrityError:
            return "duplicate"
    return "stored"


def list_devices(path: str, region: str, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    out = []
    with store.engine_for(path).connect() as c:
        for d in c.execute(select(D).where(D.c.region == region)).all():
            last = c.execute(select(R).where(R.c.device_id == d.id).order_by(R.c.ts.desc()).limit(1)).first()
            out.append({"id": d.id, "name": d.name, "lat": d.lat, "lon": d.lon, "active": bool(d.active),
                        "last_seen": None if last is None else last.received_at,
                        "online": last is not None and now - last.received_at < OFFLINE_AFTER_S,
                        "last_reading": None if last is None else {"ts": last.ts, "temp_c": last.temp_c, "humidity_pct": last.humidity_pct, "smoke_ppm": last.smoke_ppm}})
    return out


def deactivate(path: str, device_id: str) -> bool:
    with store.engine_for(path).begin() as c:
        return c.execute(update(D).where(D.c.id == device_id).values(active=0)).rowcount == 1
