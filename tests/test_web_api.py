"""Tests for the website API (docs/WEBSITE.md, 4.4). Uses small made-up published files in a
temporary folder, so it runs without the real data."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import audit
import auth
import main
import ratelimit
import web_api

IST = timezone(timedelta(hours=5, minutes=30))
SQUARE = [[79.0, 30.0], [79.2, 30.0], [79.2, 30.2], [79.0, 30.2], [79.0, 30.0]]   # one made-up district
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    """Each test starts with an empty rate-limit window, and leaves one behind for other test files."""
    ratelimit._hits.clear()
    yield
    ratelimit._hits.clear()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    web = tmp_path / "web"
    web.mkdir()
    (web / "districts.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"district": "Testpur", "division": "garhwal"},
         "geometry": {"type": "Polygon", "coordinates": [SQUARE]}}]}))
    (web / "meta.json").write_text(json.dumps({"region": "test", "labels_from": "2018-04-01", "labels_to": "2026-06-28",
                                               "detections_to": "2026-06-28", "live_detections": False, "model_version": None}))
    (web / "history.json").write_text(json.dumps({"unit": "forest fire cell-days", "seasons": [2025, 2026], "partial_seasons": [],
                                                  "by_season": {"2025": 3, "2026": 4}, "by_district_season": {"Testpur": {"2025": 3, "2026": 4}},
                                                  "by_season_month": {}, "repeat_min_seasons": 3, "repeat_cells": 0, "total": 7}))
    for n in ("cells.json", "detections.json", "villages.json"):
        (web / n).write_text("{}")
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(web))
    monkeypatch.setenv("AGNIMARG_WEB_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("AGNIMARG_UPLOADS_DIR", str(tmp_path / "uploads"))
    return TestClient(main.app)


ROLES = {"field1": "field_staff", "official1": "official", "viewer1": "viewer"}


def _token(client, user, password):
    """A signed token for a demo user, issued directly: the login route has a strict rate limit
    (tested in test_api.py) that many logins in a row would trip."""
    assert auth.verify_credentials(user, password)["role"] == ROLES[user]
    return {"Authorization": "Bearer " + auth.issue_token(user, ROLES[user])}


def _form(**over):
    t = (datetime.now(IST) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    return {"lat": "30.1", "lon": "79.1", "fire_time": t, "size_class": "small (1-10 ha)", "note": "smoke on the ridge", **over}


def test_meta_and_layers_load(client):
    m = client.get("/api/v1/meta").json()
    assert m["labels_to"] == "2026-06-28" and any("not live" in w for w in m["warnings"])
    assert client.get("/api/v1/layers/districts").status_code == 200
    assert client.get("/api/v1/layers/nonsense").status_code == 404
    assert client.get("/api/v1/history?district=Testpur").json()["by_season"] == {"2025": 3, "2026": 4}


def test_missing_published_file_says_how_to_fix(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("AGNIMARG_SAMPLE_DIR", str(tmp_path / "no_sample"))   # neither real nor sample data
    r = client.get("/api/v1/meta")
    assert r.status_code == 503 and "publish_web" in r.json()["detail"]


def test_reports_need_sign_in(client):
    assert client.get("/api/v1/reports").status_code == 401
    assert client.post("/api/v1/reports", data=_form()).status_code == 401


def test_viewer_cannot_report_and_field_staff_cannot_review(client):
    assert client.post("/api/v1/reports", data=_form(), headers=_token(client, "viewer1", "demo-viewer-pass")).status_code == 403
    field = _token(client, "field1", "demo-field-pass")
    rid = client.post("/api/v1/reports", data=_form(), headers=field).json()["id"]
    assert client.post(f"/api/v1/reports/{rid}/review", json={"status": "checked"}, headers=field).status_code == 403


def test_report_round_trip_with_review_and_audit(client):
    field = _token(client, "field1", "demo-field-pass")
    before = len(audit.all_entries())
    r = client.post("/api/v1/reports", data=_form(detection_ref="snpp-2026-06-20-0815-30.1-79.1", detection_verdict="confirmed"), headers=field)
    assert r.status_code == 200 and r.json()["district"] == "Testpur"
    rid = r.json()["id"]
    official = _token(client, "official1", "demo-official-pass")
    assert client.post(f"/api/v1/reports/{rid}/review", json={"status": "checked", "note": "seen"}, headers=official).status_code == 200
    rows = client.get("/api/v1/reports", headers=_token(client, "viewer1", "demo-viewer-pass")).json()["reports"]
    mine = next(x for x in rows if x["id"] == rid)
    assert mine["status"] == "checked" and mine["reviewed_by"] == "official1" and mine["detection_verdict"] == "confirmed"
    actions = [e["action"] for e in audit.all_entries()[before:]]
    assert "field_report_added" in actions and "field_report_reviewed" in actions


@pytest.mark.parametrize("over, why", [
    ({"lat": "28.0"}, "outside"),
    ({"fire_time": (datetime.now(IST) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")}, "future"),
    ({"fire_time": (datetime.now(IST) - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M")}, "days ago"),
    ({"fire_time": "yesterday"}, "Time must"),
    ({"size_class": "huge"}, "Size"),
    ({"detection_ref": "x"}, "verdict"),
])
def test_bad_reports_are_refused(client, over, why):
    r = client.post("/api/v1/reports", data=_form(**over), headers=_token(client, "field1", "demo-field-pass"))
    assert r.status_code == 422 and why in r.json()["detail"]


def test_photo_rules_and_random_names(client, tmp_path):
    field = _token(client, "field1", "demo-field-pass")
    bad = client.post("/api/v1/reports", data=_form(), files={"photo": ("fire.jpg", b"not an image", "image/jpeg")}, headers=field)
    assert bad.status_code == 415
    ok = client.post("/api/v1/reports", data=_form(), files={"photo": ("../../evil name.png", PNG, "image/png")}, headers=field)
    assert ok.status_code == 200
    saved = os.listdir(tmp_path / "uploads")
    assert len(saved) == 1 and saved[0].endswith(".png") and "evil" not in saved[0] and len(saved[0]) == 36
    photo = client.get(f"/api/v1/reports/{ok.json()['id']}/photo", headers=field)
    assert photo.status_code == 200 and photo.content == PNG


def test_point_in_district_handles_holes():
    gj = {"features": [{"properties": {"district": "Ring"}, "geometry": {"type": "Polygon", "coordinates": [
        [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]]}}]}
    assert web_api.district_at(1, 1, gj) == "Ring"
    assert web_api.district_at(5, 5, gj) is None
    assert web_api.district_at(11, 5, gj) is None


def test_new_site_at_root_and_prototype_demo_still_served(client):
    assert "Uttarakhand fire map" in client.get("/").text
    assert "AGNIMARG" in client.get("/demo/").text
