"""Fresh clone: no published data, so the API serves the tiny synthetic sample and says so."""
import json
import os

import pytest
from fastapi.testclient import TestClient

import main
import ratelimit


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(tmp_path / "empty"))   # nothing published
    monkeypatch.setenv("AGNIMARG_WEB_DB", str(tmp_path / "web.db"))
    monkeypatch.setenv("AGNIMARG_UPLOADS_DIR", str(tmp_path / "up"))
    ratelimit._hits.clear()
    yield TestClient(main.app)
    ratelimit._hits.clear()


def test_meta_warns_that_data_is_sample(client):
    m = client.get("/api/v1/meta").json()
    assert any("SAMPLE DATA" in w for w in m["warnings"])
    assert m["sample"] is True


@pytest.mark.parametrize("layer", ["districts", "cells", "detections", "villages"])
def test_every_layer_is_served(client, layer):
    r = client.get(f"/api/v1/layers/{layer}")
    assert r.status_code == 200
    json.loads(r.content)


def test_history_is_served_and_consistent(client):
    h = client.get("/api/v1/history").json()
    assert sum(h["by_season"].values()) == h["total"]


def test_sample_cells_match_their_districts(client):
    cells = client.get("/api/v1/layers/cells").json()
    assert len(cells["districts"]) == 13
    assert all(0 <= c[1] < 13 and len(c[2]) == 8 and len(c[3]) == len(cells["seasons"]) for c in cells["cells"])


def test_real_data_wins_over_sample(client, tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (real / "meta.json").write_text(json.dumps({"region": "real", "labels_to": "2026-06-28", "detections_to": "2026-06-28",
                                                "live_detections": False}))
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(real))
    m = client.get("/api/v1/meta").json()
    assert m["region"] == "real"
    assert not any("SAMPLE DATA" in w for w in m["warnings"])
    assert client.get("/api/v1/layers/cells").status_code == 503   # real folder lacks it: no silent mixing
