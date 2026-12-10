"""Evacuation routing endpoint (Nainital pilot): any point, best candidate shelter, optional threat zones."""
import pytest
from fastapi.testclient import TestClient

import main
import ratelimit


@pytest.fixture()
def client():
    ratelimit._hits.clear()
    yield TestClient(main.app)
    ratelimit._hits.clear()


def _token(client, user="citizen1", pw="demo-citizen-pass"):
    return client.post("/api/login", json={"username": user, "password": pw}).json()["token"]


def _h(client):
    return {"Authorization": f"Bearer {_token(client)}"}


VILLAGE = {"lat": 29.42413, "lon": 79.4270401}      # Pangot, the demo village


def test_requires_login(client):
    assert client.post("/api/v1/evacuation/route", json=VILLAGE).status_code == 401


def test_route_without_zones_is_labelled(client):
    r = client.post("/api/v1/evacuation/route", json=VILLAGE, headers=_h(client))
    assert r.status_code == 200
    d = r.json()
    assert d["threat_zones_applied"] is False and d["route"]["eta_min"] > 0 and d["route"]["path_latlon"]
    assert d["shelter"]["kind"] in {"hospital", "school"}
    assert any("No threat zones" in w for w in d["warnings"])
    assert "decision support" in d["disclaimer"]


def test_route_with_simulation_applies_zones(client):
    sim = client.post("/api/simulate?mode=scenario").json()["simulation_id"]
    d = client.post("/api/v1/evacuation/route", json={**VILLAGE, "simulation_id": sim}, headers=_h(client)).json()
    assert d["threat_zones_applied"] is True and d["simulation_id"] == sim


def test_unknown_simulation(client):
    r = client.post("/api/v1/evacuation/route", json={**VILLAGE, "simulation_id": "nope"}, headers=_h(client))
    assert r.status_code == 404


def test_point_outside_coverage_rejected(client):
    r = client.post("/api/v1/evacuation/route", json={"lat": 30.5, "lon": 78.0}, headers=_h(client))
    assert r.status_code == 422 and "Nainital" in r.json()["detail"]


def test_bad_coordinates_rejected(client):
    assert client.post("/api/v1/evacuation/route", json={"lat": 999, "lon": 0}, headers=_h(client)).status_code == 422


def test_routes_to_nearest_shelter_by_time():
    import exodus, graph_data
    g = graph_data.load_graph()
    shelters = graph_data.shelter_candidates(g)
    origin = graph_data.nearest_node(g, VILLAGE["lat"], VILLAGE["lon"])
    best = exodus.route_to_best_shelter(g, origin, shelters)
    import networkx as nx
    for s in shelters:
        try:
            alt = exodus.compute_route(g, origin, s["node"])["eta_min"]
        except nx.NetworkXNoPath:        # the OSM extract has a few disconnected pieces; those shelters are skipped
            continue
        assert best["route"]["eta_min"] <= alt + 1e-6
