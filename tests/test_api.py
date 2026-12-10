"""Integration tests against the real FastAPI app, using the real road-graph
data checked into backend/data/. Slower than the unit tests (loads the full
graph once per test session) but exercises the actual HTTP surface."""
import pytest
from fastapi.testclient import TestClient

import main


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Many tests log in; reset the per-IP counters so the rate limiter does not interfere."""
    import ratelimit
    ratelimit._hits.clear()
    yield


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "ok"
    assert data["graph_nodes"] > 0
    assert data["graph_edges"] > 0


def test_get_weather_scenario_mode(client):
    r = client.get("/api/weather?mode=scenario")
    assert r.status_code == 200
    data = r.json()
    assert data["source"].startswith("seeded fire-season scenario")


def test_get_state(client):
    r = client.get("/api/state")
    assert r.status_code == 200
    data = r.json()
    assert "hotspots" in data
    assert "village_at_risk" in data
    assert "shelter" in data
    assert len(data["graph_edges"]) > 0


def test_simulate_scenario_mode(client):
    r = client.post("/api/simulate?mode=scenario")
    assert r.status_code == 200
    data = r.json()
    assert 0.0 <= data["risk_score"] <= 1.0
    assert data["signature"]
    assert "baseline_route" in data and "safe_route" in data


def test_tamper_demo_rejects(client):
    client.post("/api/simulate?mode=scenario")  # ensure there's a last simulation
    r = client.post("/api/tamper-demo")
    assert r.status_code == 200
    assert r.json()["rejected"] is True


def _login(client, username, password):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return r.json()["token"]


def test_login_rejects_bad_credentials(client):
    r = client.post("/api/login", json={"username": "authority1", "password": "wrong"})
    assert r.status_code == 401


def _sim(client):
    r = client.post("/api/simulate?mode=scenario")
    assert r.status_code == 200
    return r.json()["simulation_id"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_dispatch_approve_requires_auth_header(client):
    sim_id = _sim(client)
    r = client.post(f"/api/dispatch/approve?simulation_id={sim_id}")  # no Authorization header at all
    assert r.status_code == 401


def test_dispatch_approve_denies_citizen(client):
    sim_id = _sim(client)
    token = _login(client, "citizen1", "demo-citizen-pass")
    r = client.post(f"/api/dispatch/approve?simulation_id={sim_id}", headers=_auth(token))
    assert r.status_code == 403


def test_dispatch_approve_allows_authority(client):
    sim_id = _sim(client)
    token = _login(client, "authority1", "demo-authority-pass")
    r = client.post(f"/api/dispatch/approve?simulation_id={sim_id}", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["approved"] is True


def test_dispatch_approve_rejects_forged_role_in_body(client):
    """A client cannot claim role="authority" in the body; a citizen token still gets 403."""
    sim_id = _sim(client)
    token = _login(client, "citizen1", "demo-citizen-pass")
    r = client.post(
        f"/api/dispatch/approve?simulation_id={sim_id}",
        headers=_auth(token),
        json={"role": "authority", "actor": "forged"},
    )
    assert r.status_code == 403


def test_approve_requires_simulation_id(client):
    token = _login(client, "authority1", "demo-authority-pass")
    r = client.post("/api/dispatch/approve", headers=_auth(token))
    assert r.status_code == 400


def test_approve_unknown_simulation_id(client):
    token = _login(client, "authority1", "demo-authority-pass")
    r = client.post("/api/dispatch/approve?simulation_id=doesnotexist", headers=_auth(token))
    assert r.status_code == 404


def test_new_simulation_does_not_change_what_was_approved(client):
    """Regression for audit finding #2: a visitor running a new simulation must not
    swap the result an authority is approving. Approval is bound to the id they reviewed."""
    token = _login(client, "authority1", "demo-authority-pass")
    reviewed = _sim(client)
    _sim(client)  # someone else runs another simulation in between
    r = client.post(f"/api/dispatch/approve?simulation_id={reviewed}", headers=_auth(token))
    assert r.status_code == 200
    entries = client.get("/api/audit-log", headers=_auth(token)).json()["entries"]
    approvals = [e for e in entries if e["action"] == "dispatch_approved"]
    assert approvals[-1]["details"]["simulation_id"] == reviewed


def test_approve_twice_conflicts(client):
    token = _login(client, "authority1", "demo-authority-pass")
    sim_id = _sim(client)
    assert client.post(f"/api/dispatch/approve?simulation_id={sim_id}", headers=_auth(token)).status_code == 200
    assert client.post(f"/api/dispatch/approve?simulation_id={sim_id}", headers=_auth(token)).status_code == 409


def test_approve_expired_simulation(client, monkeypatch):
    import simulations
    token = _login(client, "authority1", "demo-authority-pass")
    sim_id = _sim(client)
    monkeypatch.setattr(simulations, "APPROVAL_WINDOW_SECONDS", -1)
    r = client.post(f"/api/dispatch/approve?simulation_id={sim_id}", headers=_auth(token))
    assert r.status_code == 410


def test_tamper_demo_by_id_leaves_simulation_intact(client):
    import simulations
    sim_id = _sim(client)
    before = simulations.get(sim_id)["signed"]["payload"]["risk_score"]
    r = client.post(f"/api/tamper-demo?simulation_id={sim_id}")
    assert r.json()["rejected"] is True
    assert simulations.get(sim_id)["signed"]["payload"]["risk_score"] == before


def test_tamper_demo_unknown_id(client):
    assert client.post("/api/tamper-demo?simulation_id=nope").status_code == 400


def test_audit_log_requires_login(client):
    assert client.get("/api/audit-log").status_code == 401


def test_audit_log_denies_citizen(client):
    token = _login(client, "citizen1", "demo-citizen-pass")
    assert client.get("/api/audit-log", headers=_auth(token)).status_code == 403


def test_audit_log_grows(client):
    token = _login(client, "authority1", "demo-authority-pass")
    before = len(client.get("/api/audit-log", headers=_auth(token)).json()["entries"])
    _sim(client)
    after = len(client.get("/api/audit-log", headers=_auth(token)).json()["entries"])
    assert after > before


def test_simulate_requires_login_when_flag_set(client, monkeypatch):
    monkeypatch.setenv("AGNIMARG_REQUIRE_AUTH_SIMULATE", "1")
    assert client.post("/api/simulate?mode=scenario").status_code == 401
    token = _login(client, "citizen1", "demo-citizen-pass")
    r = client.post("/api/simulate?mode=scenario", headers=_auth(token))
    assert r.status_code == 200
    import simulations
    assert simulations.get(r.json()["simulation_id"])["created_by"] == "citizen1"


def test_tamper_demo_requires_login_when_flag_set(client, monkeypatch):
    _sim(client)
    monkeypatch.setenv("AGNIMARG_REQUIRE_AUTH_SIMULATE", "1")
    assert client.post("/api/tamper-demo").status_code == 401
