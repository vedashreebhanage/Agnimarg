"""Phase 7 gate: device registration, authentication, reading validation, fire-signal rule, and the review queue."""
import time

import pytest

import sensors
from test_phase2 import client, login, sample_cell_point  # noqa: F401

NOW = 1_800_000_000.0


def reading(**k):
    return {"ts": NOW, "temp_c": 30.0, "humidity_pct": 40.0, "smoke_ppm": 10.0, **k}


@pytest.mark.parametrize("bad", [dict(ts=NOW + 10_000), dict(ts=NOW - 90_000), dict(ts="now"), dict(temp_c=999), dict(humidity_pct=101),
                                 dict(smoke_ppm=-1), dict(temp_c=True), dict(temp_c=None, humidity_pct=None, smoke_ppm=None)])
def test_bad_readings_rejected(bad):
    with pytest.raises(sensors.BadReading):
        sensors.validate(reading(**bad), now=NOW)


def test_good_reading_and_partial_reading_accepted():
    assert sensors.validate(reading(), now=NOW)["temp_c"] == 30.0
    assert sensors.validate({"ts": NOW, "smoke_ppm": 5}, now=NOW)["temp_c"] is None


def test_fire_signal_rule():
    f = lambda **k: sensors.is_fire_signal(sensors.validate(reading(**k), now=NOW))  # noqa: E731
    assert not f() and f(temp_c=60) and f(smoke_ppm=300) and not f(temp_c=59.9, smoke_ppm=299)


def reg(c, h, id_="node-001"):
    lat, lon = sample_cell_point()
    r = c.post("/api/v1/regions/uttarakhand/devices", json={"id": id_, "name": "Ridge", "lat": lat, "lon": lon}, headers=h)
    return r


def post(c, key, body, dev="node-001"):
    return c.post("/api/v1/sensors/readings", json=body, headers={"X-Device-Id": dev, "X-Device-Key": key})


def test_registration_rules(client):
    h = login(client)
    assert client.post("/api/v1/regions/uttarakhand/devices", json={"id": "node-001", "name": "x", "lat": 1, "lon": 1}).status_code == 401
    assert client.post("/api/v1/regions/uttarakhand/devices", json={"id": "node-001", "name": "x", "lat": 1, "lon": 1}, headers=login(client, "viewer")).status_code == 403
    assert client.post("/api/v1/regions/uttarakhand/devices", json={"id": "bad id!", "name": "x", "lat": 1, "lon": 1}, headers=h).status_code == 422
    r = reg(client, h)
    assert r.status_code == 201 and r.json()["key"].startswith("dk_")
    assert reg(client, h).status_code == 409


def test_key_is_not_stored_in_clear(client, tmp_path):
    key = reg(client, login(client)).json()["key"]
    import sqlite3, glob
    for f in glob.glob(str(tmp_path / "*.db")):
        con = sqlite3.connect(f)
        try:
            rows = con.execute("SELECT key_hash FROM devices").fetchall()
        except sqlite3.Error:
            continue
        assert rows and key not in rows[0][0] and len(rows[0][0]) == 64


def test_auth_failures_look_the_same(client):
    key = reg(client, login(client)).json()["key"]
    body = {"ts": time.time(), "temp_c": 20}
    a = post(client, "dk_wrong", body)
    b = post(client, key, body, dev="node-999")
    c = client.post("/api/v1/sensors/readings", json=body)
    assert a.status_code == b.status_code == c.status_code == 401 and a.json() == b.json() == c.json()


def test_normal_reading_stored_no_incident(client):
    h = login(client)
    key = reg(client, h).json()["key"]
    r = post(client, key, {"ts": time.time(), "temp_c": 28, "humidity_pct": 35})
    assert r.status_code == 202 and r.json() == {"status": "stored", "fire_signal": False}
    assert client.get("/api/v1/regions/uttarakhand/incidents/queue", headers=h).json()["incidents"] == []
    d = client.get("/api/v1/regions/uttarakhand/devices", headers=h).json()["devices"][0]
    assert d["online"] is True and d["last_reading"]["temp_c"] == 28


def test_fire_reading_creates_incident_for_review_and_stays_hidden_from_public(client):
    h = login(client)
    key = reg(client, h).json()["key"]
    r = post(client, key, {"ts": time.time(), "temp_c": 75, "smoke_ppm": 500})
    assert r.json()["fire_signal"] is True
    q = client.get("/api/v1/regions/uttarakhand/incidents/queue", headers=h).json()["incidents"]
    assert len(q) == 1 and q[0]["status"] == "new" and q[0]["district"]
    assert client.get("/api/v1/regions/uttarakhand/incidents").json()["incidents"] == []     # nothing is public until an officer verifies


def test_rate_limit_duplicates_and_bad_input(client):
    h = login(client)
    key = reg(client, h).json()["key"]
    t = time.time()
    assert post(client, key, {"ts": t, "temp_c": 20}).status_code == 202
    assert post(client, key, {"ts": t + 1, "temp_c": 20}).status_code == 429            # faster than one per 5 s
    assert post(client, key, {"ts": t + 1, "temp_c": 999}).status_code == 422
    assert post(client, key, {"ts": t + 1}).status_code == 422                           # no measurement at all


def test_deactivated_device_cannot_post(client):
    h = login(client)
    key = reg(client, h).json()["key"]
    assert client.delete("/api/v1/devices/node-001", headers=h).status_code == 200
    assert post(client, key, {"ts": time.time(), "temp_c": 20}).status_code == 401
    assert client.delete("/api/v1/devices/zzz", headers=h).status_code == 404
