"""Phase 2 gate: incident engine rules, FIRMS parsing, danger index, and the incident/danger endpoints."""
import json
import os
import time

import pytest
import requests
from fastapi.testclient import TestClient

import danger
import firms
import incident_store
import incidents as inc
import main
import ratelimit
import store

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NOW = 1_800_000_000.0


def det(lat, lon, ts, sat="N", forest=True, frp=5.0):
    return {"lat": lat, "lon": lon, "ts": ts, "satellite": sat, "frp_mw": frp, "in_forest": forest, "district": "Nainital"}


# ---- engine
def test_nearby_detections_form_one_incident():
    r = inc.ingest([det(29.40, 79.40, NOW), det(29.405, 79.405, NOW + 600, "N20"), det(29.41, 79.41, NOW + 900)], [], "u", NOW + 1000)
    assert r["created"] == 1 and r["changed"][0]["n_detections"] == 3 and r["changed"][0]["max_frp"] == 5.0


def test_far_detections_make_separate_incidents():
    r = inc.ingest([det(29.4, 79.4, NOW), det(29.9, 79.9, NOW)], [], "u", NOW)
    assert r["created"] == 2


def test_non_forest_detections_are_dropped():
    r = inc.ingest([det(29.4, 79.4, NOW, forest=False)], [], "u", NOW)
    assert r["created"] == 0 and r["dropped_non_forest"] == 1 and r["changed"] == []


def test_duplicates_are_ignored_and_new_sighting_extends_open_incident():
    first = inc.ingest([det(29.4, 79.4, NOW)], [], "u", NOW)["changed"]
    again = inc.ingest([det(29.4, 79.4, NOW)], first, "u", NOW + 5)
    assert again["duplicates"] == 1 and again["created"] == 0
    more = inc.ingest([det(29.401, 79.401, NOW + 7200)], first, "u", NOW + 7300)
    assert more["created"] == 0 and more["changed"][0]["n_detections"] == 2 and more["changed"][0]["last_seen"] == NOW + 7200


def test_old_incident_does_not_absorb_new_fire_at_same_place():
    first = inc.ingest([det(29.4, 79.4, NOW)], [], "u", NOW)["changed"]
    later = NOW + (inc.JOIN_HOURS + 1) * 3600
    r = inc.ingest([det(29.4, 79.4, later)], first, "u", later)
    assert r["created"] == 1


def test_quiet_incident_auto_closes():
    first = inc.ingest([det(29.4, 79.4, NOW)], [], "u", NOW)["changed"]
    r = inc.ingest([], first, "u", NOW + (inc.CLOSE_HOURS + 1) * 3600)
    assert r["changed"][0]["status"] == "closed" and r["changed"][0]["timeline"][-1]["by"] == "system"


def test_lifecycle_rules():
    i = inc.ingest([det(29.4, 79.4, NOW)], [], "u", NOW)["changed"][0]
    with pytest.raises(ValueError):
        inc.transition(i, "closed", "o")                      # cannot skip verification
    inc.transition(i, "verified", "o", "seen by patrol", NOW + 1800)
    assert inc.response_minutes(i) == 30.0
    inc.transition(i, "contained", "o"); inc.transition(i, "closed", "o")
    with pytest.raises(ValueError):
        inc.transition(i, "verified", "o")                    # closed is final


def test_ingest_is_order_independent():
    ds = [det(29.40, 79.40, NOW), det(29.41, 79.41, NOW + 100), det(29.42, 79.42, NOW + 200)]
    a = inc.ingest(ds, [], "u", NOW)["changed"]
    b = inc.ingest(list(reversed(ds)), [], "u", NOW)["changed"]
    assert len(a) == len(b) == 1 and a[0]["n_detections"] == b[0]["n_detections"] == 3


# ---- FIRMS parsing
CSV = ("latitude,longitude,bright_ti4,acq_date,acq_time,satellite,confidence,frp\n"
       "29.4,79.4,330,2026-04-15,0830,N,n,4.2\n29.5,79.5,330,2026-04-15,830,N20,h,\n29.6,79.6,330,2026-04-15,0830,N,l,1\nbad,row\n")


def test_nrt_parser_drops_low_confidence_and_bad_rows():
    d = firms.parse_nrt_csv(CSV)
    assert len(d) == 2 and d[0]["ts"] == 1776241800.0 and d[1]["frp_mw"] is None and d[1]["ts"] == d[0]["ts"]


# ---- danger index
def test_danger_index_orders_weather_sensibly():
    mild, hot = danger.score(18, 70, 6, 0), danger.score(38, 15, 35, 10)
    assert mild < 25 and hot > 80 and danger.classify(mild) == "low" and danger.classify(hot) == "extreme"
    assert danger.score(30, 40, 15, 3) < danger.score(30, 30, 15, 3) < danger.score(30, 20, 15, 3)   # drier air, more danger
    assert 0 <= danger.score(-50, 200, 0, 0) <= 100 and danger.score(80, -10, 500, 99) == 100.0


def test_dry_day_counter_resets_on_rain():
    p = {"daily": {"time": ["a", "b", "c", "d"], "precipitation_sum": [0, 0, 12, 0], "temperature_2m_max": [30] * 4,
                   "relative_humidity_2m_min": [30] * 4, "wind_speed_10m_max": [10] * 4}}
    assert [x["dry_days"] for x in danger.parse_daily(p)] == [1, 2, 0, 1]


# ---- endpoints
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(tmp_path / "none"))
    monkeypatch.setenv("AGNIMARG_WEB_DB", str(tmp_path / "inc.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    ratelimit._hits.clear()
    store.reset_for_tests()
    yield TestClient(main.app)
    store.reset_for_tests()


def login(c, user="officer"):
    import auth
    want_official = user == "officer"
    name = next(n for n, (pw, role) in auth._DEMO_PASSWORDS.items() if (role in auth.CAN_REVIEW) == want_official)
    r = c.post("/api/login", json={"username": name, "password": auth._DEMO_PASSWORDS[name][0]})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def sample_cell_point():
    cells = json.load(open(os.path.join(ROOT, "data", "sample", "uttarakhand", "cells.json")))["cells"]
    c = cells[0][2]
    return sum(c[1::2]) / 4, sum(c[0::2]) / 4


def test_ingest_requires_official(client):
    assert client.post("/api/v1/regions/uttarakhand/incidents/ingest", json={"detections": []}).status_code == 401
    assert client.post("/api/v1/regions/uttarakhand/incidents/ingest", json={"detections": []}, headers=login(client, "viewer")).status_code == 403


def test_full_incident_flow(client):
    lat, lon = sample_cell_point()
    h = login(client)
    body = {"detections": [{"lat": lat, "lon": lon, "ts": time.time() - 3600, "satellite": "N", "frp_mw": 6.0, "in_forest": False},
                           {"lat": 10.0, "lon": 10.0, "ts": time.time(), "satellite": "N"}]}
    r = client.post("/api/v1/regions/uttarakhand/incidents/ingest", json=body, headers=h).json()
    assert r["created"] == 1 and r["dropped_non_forest"] == 1          # caller's in_forest flag is ignored; server decides
    assert client.get("/api/v1/regions/uttarakhand/incidents").json()["incidents"] == []   # unreviewed: hidden from citizens
    q = client.get("/api/v1/regions/uttarakhand/incidents/queue", headers=h).json()["incidents"]
    iid = q[0]["id"]
    assert client.get(f"/api/v1/incidents/{iid}").status_code == 404
    assert client.post(f"/api/v1/incidents/{iid}/status", json={"status": "closed"}, headers=h).status_code == 409
    ok = client.post(f"/api/v1/incidents/{iid}/status", json={"status": "verified", "note": "patrol confirmed"}, headers=h).json()
    assert ok["status"] == "verified" and ok["response_minutes"] is not None
    pub = client.get("/api/v1/regions/uttarakhand/incidents").json()["incidents"]
    assert [i["id"] for i in pub] == [iid]
    assert "timeline" not in client.get(f"/api/v1/incidents/{iid}").json()
    assert len(client.get(f"/api/v1/incidents/{iid}", headers=h).json()["timeline"]) == 2
    assert client.post("/api/v1/incidents/nope/status", json={"status": "verified"}, headers=h).status_code == 404
    # re-sending the same detection must not create a second incident
    assert client.post("/api/v1/regions/uttarakhand/incidents/ingest", json=body, headers=h).json()["duplicates"] == 1


def test_refresh_without_key_explains(client, monkeypatch):
    monkeypatch.delenv("AGNIMARG_FIRMS_MAP_KEY", raising=False)
    r = client.post("/api/v1/regions/uttarakhand/incidents/refresh", headers=login(client))
    assert r.status_code == 503 and "MAP_KEY" in r.json()["detail"]


def test_danger_endpoint_and_failure(client, monkeypatch):
    import incidents_api as ia
    ia._danger_cache.clear()
    day = [{"date": "d", "score": 50, "class": "high"}]
    monkeypatch.setattr(ia.danger, "fetch", lambda lat, lon, **k: day)
    d = client.get("/api/v1/regions/uttarakhand/danger?district=Almora").json()
    assert d["districts"][0]["district"] == "Almora" and d["warnings"]                     # sample warning present
    assert client.get("/api/v1/regions/uttarakhand/danger?district=Nowhere").status_code == 404
    ia._danger_cache.clear()
    def boom(*a, **k): raise requests.ConnectionError("down")
    monkeypatch.setattr(ia.danger, "fetch", boom)
    assert client.get("/api/v1/regions/uttarakhand/danger").status_code == 503
