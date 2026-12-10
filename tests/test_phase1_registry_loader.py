"""Region registry endpoints and the loader's row builders (no database needed)."""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

import main
import ratelimit
import registry

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import load_to_postgis as L  # noqa: E402

SAMPLE = os.path.join(ROOT, "data", "sample", "uttarakhand")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(tmp_path / "none"))     # fall back to the sample files
    monkeypatch.delenv("DATABASE_URL", raising=False)
    ratelimit._hits.clear()
    return TestClient(main.app)


def test_registry_lists_ready_and_planned():
    codes = {r["code"]: r["status"] for r in registry.regions()}
    assert codes["uttarakhand"] == "ready" and codes["madhya_pradesh"] == "planned"


def test_registry_rejects_bad_files(tmp_path, monkeypatch):
    f = tmp_path / "r.yaml"
    f.write_text("regions:\n  - {code: a, name: A, iso: X, status: done}\n")
    monkeypatch.setenv("AGNIMARG_REGIONS_FILE", str(f))
    with pytest.raises(ValueError, match="status"):
        registry.regions()
    f.write_text("regions:\n  - {code: a, name: A, iso: X, status: ready}\n  - {code: a, name: B, iso: Y, status: ready}\n")
    with pytest.raises(ValueError, match="duplicate"):
        registry.regions()


def test_regions_endpoint(client):
    d = client.get("/api/v1/regions").json()["regions"]
    assert [r["code"] for r in d][0] == "uttarakhand" and len(d) >= 5


def test_districts_of_ready_region(client):
    d = client.get("/api/v1/regions/uttarakhand/districts").json()
    assert len(d["districts"]) == 13 and d["districts"][0]["name"] == "Almora"


def test_planned_region_says_not_loaded(client):
    r = client.get("/api/v1/regions/odisha/districts")
    assert r.status_code == 409 and "not been loaded" in r.json()["detail"]


def test_unknown_region_404(client):
    assert client.get("/api/v1/regions/atlantis/districts").status_code == 404


def test_locate_finds_district_and_rejects_outside(client):
    gj = json.load(open(os.path.join(SAMPLE, "districts.geojson")))
    ring = gj["features"][0]["geometry"]["coordinates"][0]
    lon = sum(p[0] for p in ring[:4]) / 4
    lat = sum(p[1] for p in ring[:4]) / 4
    r = client.get(f"/api/v1/regions/uttarakhand/locate?lat={lat}&lon={lon}").json()
    assert r["district"] == gj["features"][0]["properties"]["district"] and r["engine"] == "python"
    assert client.get("/api/v1/regions/uttarakhand/locate?lat=10&lon=10").status_code == 404
    assert client.get("/api/v1/regions/uttarakhand/locate?lat=95&lon=10").status_code == 422


# ---- loader builders
def test_polygon_and_centre_wkt():
    c = [79.0, 29.0, 79.1, 29.0, 79.1, 29.1, 79.0, 29.1]
    assert L.polygon_wkt(c).startswith("POLYGON((79.0 29.0,79.1 29.0") and L.polygon_wkt(c).endswith("79.0 29.0))")
    assert L.centre_wkt(c) == "POINT(79.05 29.05)"
    with pytest.raises(ValueError):
        L.polygon_wkt([1, 2, 3])


def test_builders_cover_every_sample_row():
    cells = json.load(open(os.path.join(SAMPLE, "cells.json")))
    ids = {n: i + 1 for i, n in enumerate(cells["districts"])}
    rows = L.cell_rows(cells, 1, ids)
    assert len(rows) == len(cells["cells"]) and all(r["district"] in ids.values() for r in rows)
    assert len({r["cell"] for r in rows}) == len(rows)
    det = json.load(open(os.path.join(SAMPLE, "detections.json")))
    assert len(L.detection_rows(det, 1)) == len(det["detections"])
    vil = json.load(open(os.path.join(SAMPLE, "villages.json")))
    assert len(L.village_rows(vil, 1)) == len(vil["villages"])
    risk = json.load(open(os.path.join(SAMPLE, "risk.json")))
    rr = L.risk_rows(risk, 7, ids)
    assert len(rr) == len(risk["cells"]) and all(0 <= r["p"] <= 1 for r in rr)
