"""Phase 6 gate: security headers, body cap, request ids, metrics access, audit verification endpoint."""
import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient

import audit
import hardening
import main
import ratelimit
import store
from test_phase2 import login  # noqa: F401


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AGNIMARG_WEB_DB", str(tmp_path / "w.db"))
    ratelimit._hits.clear()
    store.reset_for_tests()
    yield TestClient(main.app)
    store.reset_for_tests()


def test_security_headers_everywhere_and_strict_csp_only_on_api(c):
    api = c.get("/api/health")
    for k in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Permissions-Policy", "X-Request-ID"):
        assert k in api.headers
    assert "default-src 'none'" in api.headers["Content-Security-Policy"] and api.headers["Cache-Control"] == "no-store"
    page = c.get("/")
    assert page.headers["X-Content-Type-Options"] == "nosniff" and "Content-Security-Policy" not in page.headers   # would break the map CDN assets
    assert "Strict-Transport-Security" not in api.headers


def test_hsts_only_in_production(c, monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", "production")
    assert "max-age" in c.get("/api/health").headers["Strict-Transport-Security"]


def test_request_ids_are_unique(c):
    assert len({c.get("/api/health").headers["X-Request-ID"] for _ in range(5)}) == 5


def test_oversized_body_rejected_before_handler(c):
    r = c.post("/api/login", content=b"x", headers={"Content-Length": str(hardening.MAX_BODY_BYTES + 1), "Content-Type": "application/json"})
    assert r.status_code == 413 and r.headers["X-Content-Type-Options"] == "nosniff"


def test_rate_limited_responses_also_get_headers(c):
    codes = []
    for _ in range(8):
        r = c.post("/api/login", json={"username": "x", "password": "y"})
        codes.append(r.status_code)
    assert 429 in codes and "X-Request-ID" in r.headers


def test_access_log_has_path_but_never_the_query_string(c, caplog):
    with caplog.at_level(logging.INFO, logger="agnimarg.access"):
        c.get("/api/v1/subscriptions/confirm?token=SECRETTOKEN")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "/api/v1/subscriptions/confirm" in text and "SECRETTOKEN" not in text


def test_metrics_hidden_without_token_and_protected_with_one(c, monkeypatch):
    monkeypatch.delenv("AGNIMARG_METRICS_TOKEN", raising=False)
    assert c.get("/api/metrics").status_code == 404
    monkeypatch.setenv("AGNIMARG_METRICS_TOKEN", "s3cret")
    assert c.get("/api/metrics").status_code == 401
    assert c.get("/api/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    c.get("/api/health")
    ok = c.get("/api/metrics", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200 and "agnimarg_http_requests_total" in ok.text and "agnimarg_uptime_seconds" in ok.text


def test_audit_verify_endpoint_authority_only_and_detects_tampering(c, tmp_path):
    assert c.get("/api/audit-log/verify").status_code == 401
    assert c.get("/api/audit-log/verify", headers=login(c, "viewer")).status_code == 403
    import auth
    name = next(n for n, (pw, role) in auth._DEMO_PASSWORDS.items() if role == "authority")
    tok = c.post("/api/login", json={"username": name, "password": auth._DEMO_PASSWORDS[name][0]}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    ok = c.get("/api/audit-log/verify", headers=h).json()
    assert ok["ok"] is True and ok["entries"] >= 1
    con = sqlite3.connect(tmp_path / "audit.db")
    con.execute("UPDATE audit_log SET actor = 'mallory' WHERE seq = 1")
    con.commit(); con.close()
    bad = c.get("/api/audit-log/verify", headers=h).json()
    assert bad["ok"] is False and bad["first_bad_seq"] == 1
