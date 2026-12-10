"""Incident engine (Phase 2): turns raw satellite detections into incidents, the unit officers act on.

Rules (each is tested):
- Detections not in forest (crop burning, built-up) are dropped, the weakness FSI's alerts are criticised for.
- A detection joins an open incident when it is within JOIN_KM of any detection already in it and within JOIN_HOURS of its
  last sighting; otherwise it starts a new incident. Duplicate detections (same place, time, satellite) are ignored.
- Open incidents with no new detection for CLOSE_HOURS close themselves ("auto: no detections").
- Officers move an incident along new -> verified -> contained -> closed (or dismiss it as a false alarm); every
  change is stored in its timeline and written to the audit log by the caller."""
from __future__ import annotations

import math
import time
import uuid

JOIN_KM = 2.0
JOIN_HOURS = 72
CLOSE_HOURS = 96
MAX_STORED_DETECTIONS = 300
OPEN = ("new", "verified", "contained")
TRANSITIONS = {"new": {"verified", "dismissed"}, "verified": {"contained", "closed"},
               "contained": {"closed", "verified"}, "closed": set(), "dismissed": set()}


def km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(a))


def _key(d: dict) -> tuple:
    return (round(d["lat"], 4), round(d["lon"], 4), int(d["ts"]), d.get("satellite"))


def _summarise(inc: dict) -> None:
    dets = inc["detections"]
    inc["n_detections"] = len(dets)
    inc["lat"] = sum(d["lat"] for d in dets) / len(dets)
    inc["lon"] = sum(d["lon"] for d in dets) / len(dets)
    inc["first_seen"] = min(d["ts"] for d in dets)
    inc["last_seen"] = max(d["ts"] for d in dets)
    frps = [d["frp_mw"] for d in dets if d.get("frp_mw") is not None]
    inc["max_frp"] = max(frps) if frps else None


def ingest(detections: list[dict], open_incidents: list[dict], region: str, now: float | None = None) -> dict:
    """detections: [{lat, lon, ts (epoch s), satellite, frp_mw?, in_forest}]. open_incidents: dicts as stored.
    Returns {'changed': [incident dicts to save], 'created': n, 'dropped_non_forest': n, 'duplicates': n}."""
    now = time.time() if now is None else now
    forest = [d for d in detections if d.get("in_forest")]
    out = {"dropped_non_forest": len(detections) - len(forest), "duplicates": 0, "created": 0}
    by_id = {i["id"]: i for i in open_incidents}
    seen = {i["id"]: {_key(d) for d in i["detections"]} for i in open_incidents}
    changed: dict[str, dict] = {}
    for d in sorted(forest, key=lambda x: x["ts"]):
        target = None
        for inc in by_id.values():
            if _key(d) in seen[inc["id"]]:
                out["duplicates"] += 1
                target = False
                break
            if d["ts"] - inc["last_seen"] > JOIN_HOURS * 3600:
                continue
            if any(km(d["lat"], d["lon"], e["lat"], e["lon"]) <= JOIN_KM for e in inc["detections"][-MAX_STORED_DETECTIONS:]):
                target = inc
                break
        if target is False:
            continue
        if target is None:
            target = {"id": uuid.uuid4().hex[:12], "region": region, "status": "new", "district": d.get("district"),
                      "detections": [], "timeline": [{"at": now, "event": "created", "by": "system"}]}
            by_id[target["id"]] = target
            seen[target["id"]] = set()
            out["created"] += 1
        target["detections"].append({k: d.get(k) for k in ("lat", "lon", "ts", "satellite", "frp_mw", "confidence")})
        seen[target["id"]].add(_key(d))
        target["detections"] = target["detections"][-MAX_STORED_DETECTIONS:]
        if not target.get("district"):
            target["district"] = d.get("district")
        _summarise(target)
        target["updated_at"] = now
        changed[target["id"]] = target
    # auto-close quiet incidents
    for inc in by_id.values():
        if inc["status"] in OPEN and now - inc["last_seen"] > CLOSE_HOURS * 3600 and inc["id"] not in changed:
            inc["status"] = "closed"
            inc["timeline"].append({"at": now, "event": "closed", "by": "system", "note": "no new detections"})
            inc["updated_at"] = now
            changed[inc["id"]] = inc
    out["changed"] = list(changed.values())
    return out


def transition(inc: dict, new_status: str, by: str, note: str = "", now: float | None = None) -> None:
    """Raises ValueError for a move the lifecycle does not allow."""
    if new_status not in TRANSITIONS.get(inc["status"], set()):
        raise ValueError(f"cannot go from {inc['status']} to {new_status}")
    inc["status"] = new_status
    inc["timeline"].append({"at": time.time() if now is None else now, "event": new_status, "by": by, "note": note[:500]})


def response_minutes(inc: dict) -> float | None:
    """Minutes from the first satellite sighting to an officer verifying it (the number a department wants to shrink)."""
    for e in inc["timeline"]:
        if e["event"] == "verified":
            return round((e["at"] - inc["first_seen"]) / 60, 1)
    return None
