"""Phase 4 gate: exposure rules (who is in the path, what to advise, where to go) and the exposure endpoint."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

import exposure as X
import main
import ratelimit
import store
import weather
from test_phase2 import login, sample_cell_point  # noqa: F401  (shared helpers)
from test_phase2 import client  # noqa: F401  (shared fixture)

LAT, LON = 29.4, 79.4


def dest(lat, lon, bearing, km_):
    from sentinel import _destination_point
    return _destination_point(lat, lon, bearing, km_)


def village(name, lat, lon, pop=100):
    return {"name": name, "lat": lat, "lon": lon, "population": pop}


def test_wind_from_west_threatens_the_east_not_the_west():
    east = dest(LAT, LON, 90, 1.0)
    west = dest(LAT, LON, 270, 1.0)
    r = X.compute(LAT, LON, 20, 270, 0.6, [village("E", *east), village("W", *west)], [])
    assert [a["name"] for a in r["affected"]] == ["E"]


def test_nearer_villages_get_more_urgent_advice():
    near, mid = dest(LAT, LON, 90, 0.3), dest(LAT, LON, 90, 3.0)
    r = X.compute(LAT, LON, 20, 270, 0.6, [village("mid", *mid), village("near", *near)], [])
    by = {a["name"]: a["level"] for a in r["affected"]}
    assert by["near"] == "evacuate now" and r["affected"][0]["name"] == "near"
    assert by["mid"] in ("prepare to leave", "evacuate now", "stay alert")


def test_far_village_unaffected_and_zero_wind_gives_small_cones():
    r = X.compute(LAT, LON, 0, 0, 0.1, [village("far", *dest(LAT, LON, 90, 80))], [])
    assert r["affected"] == [] and r["cones"]["6h"]["radius_km"] < 2


def test_shelter_inside_cone_is_not_offered():
    v = dest(LAT, LON, 90, 0.5)
    in_cone = dest(LAT, LON, 90, 1.0)
    safe = dest(LAT, LON, 0, 8.0)                     # north, well off the downwind axis
    shelters = [{"name": "in cone", "kind": "school", "lat": in_cone[0], "lon": in_cone[1]},
                {"name": "safe", "kind": "school", "lat": safe[0], "lon": safe[1], "verified": True}]
    r = X.compute(LAT, LON, 20, 270, 0.6, [village("V", *v)], shelters)
    best = r["affected"][0]["nearest_safe_shelter"]
    assert best["name"] == "safe" and best["verified"] is True and best["km"] > 5


def test_no_shelter_in_range_says_none_and_unverified_is_labelled():
    v = dest(LAT, LON, 90, 0.5)
    far = dest(LAT, LON, 0, 200)
    r = X.compute(LAT, LON, 20, 270, 0.6, [village("V", *v)], [{"name": "far", "lat": far[0], "lon": far[1]}])
    assert r["affected"][0]["nearest_safe_shelter"] is None
    near = dest(LAT, LON, 0, 6)
    r = X.compute(LAT, LON, 20, 270, 0.6, [village("V", *v)], [{"name": "c", "lat": near[0], "lon": near[1]}])
    assert r["affected"][0]["nearest_safe_shelter"]["verified"] is False
    assert any("unverified" in l for l in r["limits"])


def test_population_counted_only_where_known():
    v = dest(LAT, LON, 90, 0.3)
    r = X.compute(LAT, LON, 20, 270, 0.6, [village("a", *v, pop=250), village("b", *dest(LAT, LON, 90, 0.35), pop=None)], [])
    assert r["population_known"]["evacuate now"] == 250 and r["counts"]["evacuate now"] == 2


def test_exposure_endpoint(client, monkeypatch):
    lat, lon = sample_cell_point()
    h = login(client)
    wind = {"source": "open-meteo (live)", "wind_speed_kmh": 20, "wind_direction_deg": 270, "temperature_c": 30, "humidity_pct": 20}
    monkeypatch.setattr(weather, "fetch_live_weather", lambda a, b: wind)
    client.post("/api/v1/regions/uttarakhand/incidents/ingest", headers=h,
                json={"detections": [{"lat": lat, "lon": lon, "ts": time.time(), "satellite": "N", "frp_mw": 10}]})
    iid = client.get("/api/v1/regions/uttarakhand/incidents/queue", headers=h).json()["incidents"][0]["id"]
    assert client.get(f"/api/v1/incidents/{iid}/exposure").status_code == 401
    assert client.get(f"/api/v1/incidents/{iid}/exposure", headers=login(client, "viewer")).status_code == 403
    r = client.get(f"/api/v1/incidents/{iid}/exposure", headers=h).json()
    assert set(r["cones"]) == {"1h", "3h", "6h"} and r["limits"] and any("SAMPLE" in w for w in r["warnings"])
    monkeypatch.setattr(weather, "fetch_live_weather", lambda a, b: {**wind, "source": "fallback (open-meteo unreachable)"})
    assert any("fallback" in w.lower() or "unavailable" in w.lower() for w in client.get(f"/api/v1/incidents/{iid}/exposure", headers=h).json()["warnings"])
    assert client.get("/api/v1/incidents/zzz/exposure", headers=h).status_code == 404
