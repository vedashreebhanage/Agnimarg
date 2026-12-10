"""AGNIMARG software-only prototype — FastAPI backend.

Ties together INTAKE (graph_data + weather), SENTINEL (sentinel.py),
EXODUS (exodus.py) and INTERFACE (this file's API + audit log) for the
one-night mid-sem-review demo. Serves the static frontend too, so the whole
thing runs from a single `uvicorn backend.main:app` command with no separate
frontend build/deploy step.

Run from the repo root:
    uvicorn backend.main:app --reload
Then open http://127.0.0.1:8000/
"""
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))  # allow `import sentinel` etc. when run as a package

from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import audit
import auth
import cache
import config_guard
import db
import exodus
import graph_data
import intake
import risk_grid
import sentinel
import simulations
import weather as weather_mod
import accounts_api
import hardening
import incidents_api
import notify_api
import sensors_api
import web_api
from ratelimit import RateLimitMiddleware

logger = logging.getLogger("agnimarg")

app = FastAPI(title="AGNIMARG Prototype API")
app.add_middleware(RateLimitMiddleware)
app.add_middleware(hardening.HardeningMiddleware)   # outermost: wraps every response, including rate-limit 429s

# Fine for this demo (falls back to a fixed, publicly-known key) — but a real
# deployment must set these, or every payload signature / session token is
# forgeable by anyone who reads this open-source repo. Warn loudly rather
# than fail silently into an insecure default.
if sentinel.USING_DEFAULT_SIGNING_KEY:
    logger.warning("AGNIMARG_SIGNING_KEY is not set — using the public demo default. Do not use this outside a local demo.")
if auth.USING_DEFAULT_AUTH_SECRET:
    logger.warning("AGNIMARG_AUTH_SECRET is not set — using the public demo default. Do not use this outside a local demo.")

config_guard.enforce()  # raises in production if public demo secrets are still in use

_ROAD_GRAPH = graph_data.load_graph()
_EVENT = graph_data.load_hotspot_event()
_VILLAGE_NODE = graph_data.nearest_node(_ROAD_GRAPH, _EVENT["village_at_risk"]["lat"], _EVENT["village_at_risk"]["lon"])
_SHELTERS = graph_data.shelter_candidates(_ROAD_GRAPH)
MAX_SNAP_KM = 2.0
EVAC_DISCLAIMER = ("Precautionary decision support for officials, not an instruction to the public. Threat zones are "
                   "worst-case areas, not forecasts. Shelters are candidates (hospitals and schools) that nobody has verified.")
_SHELTER_NODE = graph_data.nearest_node(_ROAD_GRAPH, _EVENT["shelter"]["lat"], _EVENT["shelter"]["lon"])

class LoginRequest(BaseModel):
    username: str
    password: str


@app.get("/api/health")
def health():
    """Basic liveness/readiness check — matches the master blueprint's Phase 0
    DoD ('Flask returns {status: ok} on /'), adapted since our root path
    serves the frontend instead."""
    return {
        "status": "ok",
        "graph_nodes": _ROAD_GRAPH.number_of_nodes(),
        "graph_edges": _ROAD_GRAPH.number_of_edges(),
        "event_label": _EVENT["label"],
        "database": db.check(),
        "redis": cache.check(),
    }


def _require_auth(authorization: str | None) -> dict:
    """Extracts and verifies the Bearer token, returning {username, role}.
    Raises 401 if missing/invalid/expired — role is derived from the signed
    token here, never from anything the client claims in the request body."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed Authorization header.")
    token = authorization.removeprefix("Bearer ")
    payload = auth.verify_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired session token.")
    return payload


@app.post("/api/login")
def login(req: LoginRequest):
    try:
        user = auth.verify_credentials(req.username, req.password)
    except auth.AccountLocked:
        audit.record("login_locked", actor=req.username, details={})
        raise HTTPException(status_code=423, detail="Too many wrong passwords. Try again in 15 minutes or reset your password.")
    if not user:
        audit.record("login_failed", actor=req.username, details={})
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    token = auth.issue_token(user["username"], user["role"])
    audit.record("login_succeeded", actor=user["username"], details={"role": user["role"]})
    return {"token": token, "username": user["username"], "role": user["role"]}


@app.get("/api/state")
def get_state():
    graph_edges = [
        [[_ROAD_GRAPH.nodes[u]["lat"], _ROAD_GRAPH.nodes[u]["lon"]],
         [_ROAD_GRAPH.nodes[v]["lat"], _ROAD_GRAPH.nodes[v]["lon"]]]
        for u, v in _ROAD_GRAPH.edges()
    ]
    return {
        "event_label": _EVENT["label"],
        "event_note": _EVENT["note"],
        "hotspots": _EVENT["hotspots"],
        "village_at_risk": _EVENT["village_at_risk"],
        "shelter": _EVENT["shelter"],
        "graph_edges": graph_edges,
        "graph_bbox": {"south": 29.32, "west": 79.40, "north": 29.44, "east": 79.52},
    }


@app.get("/api/weather")
def get_weather(mode: Literal["scenario", "live"] = "scenario"):
    if mode == "scenario":
        return _EVENT["fire_season_scenario_weather"]
    centroid_lat = sum(h["lat"] for h in _EVENT["hotspots"]) / len(_EVENT["hotspots"])
    centroid_lon = sum(h["lon"] for h in _EVENT["hotspots"]) / len(_EVENT["hotspots"])
    return weather_mod.fetch_live_weather(centroid_lat, centroid_lon)


@app.post("/api/simulate")
def simulate(mode: Literal["scenario", "live"] = "scenario", authorization: str | None = Header(default=None)):
    # Open by default so the review demo works before login; required in production
    # or with AGNIMARG_REQUIRE_AUTH_SIMULATE=1. Either way the result is stored under
    # its own id and cannot overwrite what someone else is about to approve.
    requester = "anonymous"
    if config_guard.simulate_requires_auth():
        requester = _require_auth(authorization)["username"]
    elif authorization:
        who = auth.verify_token(authorization.removeprefix("Bearer "))
        requester = who["username"] if who else "anonymous"

    if mode == "scenario":
        active_weather = _EVENT["fire_season_scenario_weather"]
    else:
        centroid_lat = sum(h["lat"] for h in _EVENT["hotspots"]) / len(_EVENT["hotspots"])
        centroid_lon = sum(h["lon"] for h in _EVENT["hotspots"]) / len(_EVENT["hotspots"])
        active_weather = weather_mod.fetch_live_weather(centroid_lat, centroid_lon)

    corroboration = intake.corroborate(_EVENT["hotspots"])
    audit.record("hotspots_corroborated", actor="INTAKE", details={
        "confirmed": len(corroboration["confirmed"]), "unconfirmed": len(corroboration["unconfirmed"]),
        "cluster_count": corroboration["cluster_count"],
    })

    ml_risk = risk_grid.risk_for_hotspots(corroboration["confirmed"])   # None -> heuristic fallback
    signed = sentinel.build_signed_threat_payload(corroboration["confirmed"], active_weather, ml_risk=ml_risk)
    audit.record("threat_cone_generated", actor="SENTINEL", details={
        "risk_score": signed["payload"]["risk_score"], "risk_source": signed["payload"]["risk_source"],
        "signature": signed["signature"][:16] + "...",
    })

    try:
        result = exodus.process_signed_threat(_ROAD_GRAPH, signed, _VILLAGE_NODE, _SHELTER_NODE)
    except exodus.SignatureRejected as e:
        audit.record("threat_cone_rejected", actor="EXODUS", details={"reason": str(e)})
        raise HTTPException(status_code=400, detail=str(e))

    audit.record("route_computed", actor="EXODUS", details={
        "rerouted": result["rerouted"], "blocked_edges": result["blocked_edge_count"],
        "safe_eta_min": result["safe_route"]["eta_min"],
    })

    simulation_id = simulations.create(signed, result, created_by=requester)

    return {
        "simulation_id": simulation_id,
        "weather": active_weather,
        "risk_score": signed["payload"]["risk_score"],
        "risk_source": signed["payload"]["risk_source"],
        "ml_risk": signed["payload"]["ml_risk"],
        "signature": signed["signature"],
        "cones_by_hotspot": signed["payload"]["cones_by_hotspot"],
        "baseline_route": result["baseline_route"],
        "safe_route": result["safe_route"],
        "blocked_edge_count": result["blocked_edge_count"],
        "rerouted": result["rerouted"],
        "confirmed_hotspot_count": len(corroboration["confirmed"]),
        "unconfirmed_hotspots": corroboration["unconfirmed"],
    }


@app.post("/api/tamper-demo")
def tamper_demo(simulation_id: str | None = None, authorization: str | None = Header(default=None)):
    """Deliberately corrupts the last signed payload and replays it through EXODUS
    to prove Tier-1 audit finding #1 (no integrity check on the threat-cone
    payload) is actually fixed — EXODUS must reject it."""
    if config_guard.simulate_requires_auth():
        _require_auth(authorization)
    sim = simulations.get(simulation_id) if simulation_id else simulations.latest()
    if not sim:
        raise HTTPException(status_code=400, detail="Run /api/simulate first." if not simulation_id else "Unknown simulation_id.")

    # Works on a copy: the stored simulation is never modified.
    tampered = {
        "payload": {**sim["signed"]["payload"], "risk_score": 0.99},  # mutate after signing
        "signature": sim["signed"]["signature"],  # stale signature, now invalid
    }
    try:
        exodus.process_signed_threat(_ROAD_GRAPH, tampered, _VILLAGE_NODE, _SHELTER_NODE)
        audit.record("tamper_demo", actor="EXODUS", details={"result": "ACCEPTED (unexpected!)"})
        return {"rejected": False}
    except exodus.SignatureRejected as e:
        audit.record("tamper_demo", actor="EXODUS", details={"result": "REJECTED", "reason": str(e)})
        return {"rejected": True, "reason": str(e)}


@app.post("/api/dispatch/approve")
def approve_dispatch(simulation_id: str | None = None, authorization: str | None = Header(default=None)):
    """Human-in-the-loop approval gate — Tier-1 audit finding #2. Role comes
    from the server-verified session token (see _require_auth), not from
    anything the client asserts — closes the earlier version of this demo
    where any client could just claim role="authority" in the request body."""
    identity = _require_auth(authorization)
    if identity["role"] != "authority":
        audit.record("dispatch_denied", actor=identity["username"], details={"reason": "insufficient role", "role": identity["role"]})
        raise HTTPException(status_code=403, detail="Only an authority-role user can approve dispatch.")
    if not simulation_id:
        raise HTTPException(status_code=400, detail="simulation_id is required: approve the specific simulation you reviewed.")
    status = simulations.approve(simulation_id, identity["username"])
    if status == "unknown":
        raise HTTPException(status_code=404, detail="Unknown simulation_id. Run /api/simulate again.")
    if status == "expired":
        raise HTTPException(status_code=410, detail="This simulation is too old to approve. Run /api/simulate again.")
    if status == "already_approved":
        raise HTTPException(status_code=409, detail="This simulation was already approved.")
    sim = simulations.get(simulation_id)

    audit.record("dispatch_approved", actor=identity["username"], details={
        "simulation_id": simulation_id,
        "simulation_signature": sim["signed"]["signature"][:16] + "...",
        "safe_route_eta_min": sim["result"]["safe_route"]["eta_min"],
    })
    return {"approved": True, "message": "Dispatch approved. SMS alert simulated (see audit log) — no real SMS sent."}


class EvacuationRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    simulation_id: str | None = None


@app.post("/api/v1/evacuation/route")
def evacuation_route(req: EvacuationRequest, authorization: str | None = Header(default=None)):
    """Safest route from any point in the covered area (Nainital pilot) to the best candidate shelter.
    With simulation_id, roads inside that simulation's signed threat zones are blocked or penalised."""
    who = _require_auth(authorization)
    origin = graph_data.nearest_node(_ROAD_GRAPH, req.lat, req.lon)
    o = _ROAD_GRAPH.nodes[origin]
    snap_km = graph_data.km_between(req.lat, req.lon, o["lat"], o["lon"])
    if snap_km > MAX_SNAP_KM:
        raise HTTPException(status_code=422, detail="That point is outside the road network covered so far (Nainital pilot area).")

    graph, weight, zones = _ROAD_GRAPH, "base_time_min", False
    warnings = []
    if req.simulation_id:
        sim = simulations.get(req.simulation_id)
        if sim is None:
            raise HTTPException(status_code=404, detail="Unknown simulation_id. Run /api/simulate again.")
        try:
            graph = exodus.recosted_graph_for(_ROAD_GRAPH, sim["signed"])
        except exodus.SignatureRejected as e:
            audit.record("threat_cone_rejected", actor="EXODUS", details={"reason": str(e)})
            raise HTTPException(status_code=400, detail=str(e))
        weight, zones = "cost_min", True
    else:
        warnings.append("No threat zones applied: this is the normal fastest route. Pass a simulation_id to avoid threat zones.")

    found = exodus.route_to_best_shelter(graph, origin, _SHELTERS, weight)
    if found is None:
        raise HTTPException(status_code=404, detail="No shelter is reachable from that point.")
    if found["uses_blocked_road"]:
        warnings.append("Every route to a shelter crosses a threat zone. Treat this route as unsafe.")
    audit.record("evacuation_route", actor=who["username"], details={
        "simulation_id": req.simulation_id, "shelter": found["shelter"]["name"], "eta_min": found["route"]["eta_min"],
        "threat_zones_applied": zones})
    return {**found, "origin_snapped_km": round(snap_km, 2), "threat_zones_applied": zones,
            "simulation_id": req.simulation_id, "warnings": warnings, "disclaimer": EVAC_DISCLAIMER}


@app.get("/api/audit-log")
def get_audit_log(authorization: str | None = Header(default=None)):
    """Authority-only: the log names every actor and action."""
    identity = _require_auth(authorization)
    if identity["role"] != "authority":
        raise HTTPException(status_code=403, detail="Only an authority-role user can read the audit log.")
    return {"entries": audit.all_entries()}


@app.get("/api/audit-log/verify")
def verify_audit_log(authorization: str | None = Header(default=None)):
    """Authority-only: recompute the audit log's hash chain. ok=false means an entry was edited or removed."""
    identity = _require_auth(authorization)
    if identity["role"] != "authority":
        raise HTTPException(status_code=403, detail="Only an authority-role user can verify the audit log.")
    return audit.verify_chain()


@app.get("/api/metrics")
def metrics(authorization: str | None = Header(default=None)):
    return hardening.metrics_response(authorization)


# Website API (docs/WEBSITE.md). The prototype routes above are unchanged.
app.include_router(web_api.router)
app.include_router(incidents_api.router)
app.include_router(notify_api.router)
app.include_router(sensors_api.router)
app.include_router(accounts_api.router)

# The new website is served at "/"; the prototype's one-page demo now lives at "/demo/".
app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "..", "frontend"), html=True), name="frontend")
