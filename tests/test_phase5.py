"""Phase 5 gate: SSRF guard, double opt-in, officer-approved alerts, CAP validity, feeds, bulletin and burning advice."""
import socket
import time
import xml.etree.ElementTree as ET

import pytest

import bulletin
import cap
import danger
import incidents_api as ia
import notify
from test_phase2 import client, login, sample_cell_point  # noqa: F401

CAP_NS = {"c": cap.NS}


# ---- SSRF guard
def fake_dns(ip):
    return lambda host, port, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


@pytest.mark.parametrize("url", ["http://example.org/x", "ftp://example.org", "https://user:pw@example.org/", "https://example.org:6379/",
                                 "https:///nohost", "javascript:alert(1)"])
def test_webhook_url_shape_rejected(url, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("93.184.216.34"))
    with pytest.raises(notify.UnsafeTarget):
        notify.check_webhook_url(url)


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "172.16.0.9", "0.0.0.0"])
def test_webhook_to_internal_address_rejected(ip, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns(ip))
    with pytest.raises(notify.UnsafeTarget, match="non-public"):
        notify.check_webhook_url("https://evil.example.org/hook")


def test_public_webhook_allowed_and_signature_stable(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("93.184.216.34"))
    assert notify.check_webhook_url("https://hooks.example.org/a") == "https://hooks.example.org/a"
    assert notify.sign_webhook("k", b"x") == notify.sign_webhook("k", b"x") != notify.sign_webhook("k2", b"x")


def test_send_webhook_rechecks_target_and_never_follows_redirects(monkeypatch):
    seen = {}
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("93.184.216.34"))
    class R:
        def raise_for_status(self): pass
    monkeypatch.setattr(notify.requests, "post", lambda url, **k: seen.update(k) or R())
    notify.send_webhook("https://hooks.example.org/a", {"a": 1})
    assert seen["allow_redirects"] is False
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("10.0.0.1"))     # DNS changed after registration
    with pytest.raises(notify.UnsafeTarget):
        notify.send_webhook("https://hooks.example.org/a", {"a": 1})


def test_email_validation():
    assert notify.valid_email("a@b.in")
    for bad in ["a", "a@b", "a b@c.in", "a@b.in\nBcc: x@y.z", "@b.in", "a@@b.in", ""]:
        assert not notify.valid_email(bad)


# ---- CAP and feed
def test_cap_is_valid_xml_with_required_fields_and_escapes():
    xml = cap.build("id1", "agnimarg", 1_800_000_000, "Fire <near> A&B", "desc", "act", "Severe", "Almora", [[29.0, 79.0], [29.1, 79.1], [29.0, 79.0]], 1_800_086_400)
    root = ET.fromstring(xml.split("\n", 1)[1])
    for tag in ("identifier", "sender", "sent", "status", "msgType", "scope"):
        assert root.find(f"c:{tag}", CAP_NS) is not None
    info = root.find("c:info", CAP_NS)
    assert info.find("c:headline", CAP_NS).text == "Fire <near> A&B" and info.find("c:severity", CAP_NS).text == "Severe"
    assert info.find("c:area/c:polygon", CAP_NS).text.startswith("29.00000,79.00000")
    with pytest.raises(ValueError):
        cap.build("i", "s", 0, "h", "d", "i", "Catastrophic", "a")


def test_atom_feed_parses_even_when_empty():
    ET.fromstring(cap.atom_feed("t", "http://x", []).split("\n", 1)[1])
    f = ET.fromstring(cap.atom_feed("t", "http://x", [{"id": "1", "title": "a&b", "summary": "<s>", "ts": 1.0}]).split("\n", 1)[1])
    assert len(f.findall("{http://www.w3.org/2005/Atom}entry")) == 1


# ---- bulletin and advice
def day(d, cls, score=50):
    return {"date": d, "class": cls, "score": score}


def test_bulletin_ranks_districts_and_names_hot_ones():
    b = bulletin.daily("Uttarakhand", "d1", [{"district": "A", "days": [day("d1", "low", 10), day("d2", "extreme", 90)]},
                                             {"district": "B", "days": [day("d1", "very high", 70)]}], [{"status": "verified"}, {"status": "new"}])
    assert b["rows"][0]["district"] == "B" and "very high or extreme in B" in b["headline"]
    assert b["rows"][1]["week_worst"] == "extreme" and "Verified fires being handled: 1" in b["text"]
    assert bulletin.DISCLAIMER in b["text"]


def test_every_danger_class_has_burning_advice_with_disclaimer():
    for _, cls in danger.CLASSES:
        a = bulletin.burning_advice(day("d", cls))
        assert a["advice"] and a["disclaimer"]
    assert "Do not burn" in bulletin.BURN_ADVICE["high"]


# ---- endpoints
@pytest.fixture()
def env(client, monkeypatch):
    sent = {"email": [], "webhook": []}
    monkeypatch.setenv("AGNIMARG_SMTP_HOST", "smtp.test")
    monkeypatch.delenv("AGNIMARG_TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setitem(notify.TRANSPORTS, "email", lambda to, s, b: sent["email"].append((to, s, b)))
    monkeypatch.setitem(notify.TRANSPORTS, "webhook", lambda url, p: sent["webhook"].append((url, p)))
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("93.184.216.34"))
    return client, sent


def verified_incident(c, h):
    lat, lon = sample_cell_point()
    c.post("/api/v1/regions/uttarakhand/incidents/ingest", headers=h, json={"detections": [{"lat": lat, "lon": lon, "ts": time.time(), "satellite": "N", "frp_mw": 9}]})
    iid = c.get("/api/v1/regions/uttarakhand/incidents/queue", headers=h).json()["incidents"][0]["id"]
    c.post(f"/api/v1/incidents/{iid}/status", json={"status": "verified"}, headers=h)
    return iid


def test_double_opt_in_flow(env):
    c, sent = env
    body = {"email": "Villager@Example.org", "region": "uttarakhand", "district": "Almora"}
    assert c.post("/api/v1/subscriptions", json=body).status_code == 202
    assert len(sent["email"]) == 1 and "confirm?token=" in sent["email"][0][2]
    token = sent["email"][0][2].split("token=")[1].strip()
    assert notify.recipients(ia._db(), "uttarakhand", "Almora") == []                # not confirmed yet: gets nothing
    assert c.post("/api/v1/subscriptions", json=body).json() == c.post("/api/v1/subscriptions", json=body).json()
    assert c.get(f"/api/v1/subscriptions/confirm?token={token}").status_code == 200
    assert [r["target"] for r in notify.recipients(ia._db(), "uttarakhand", "Almora")] == ["villager@example.org"]
    assert notify.recipients(ia._db(), "uttarakhand", "Chamoli") == []               # other district: not included
    assert c.get("/api/v1/subscriptions/confirm?token=bogus").status_code == 404
    assert c.get(f"/api/v1/subscriptions/unsubscribe?token={token}").status_code == 200
    assert notify.recipients(ia._db(), "uttarakhand", "Almora") == []


def test_subscription_validation_and_missing_smtp(env, monkeypatch):
    c, _ = env
    assert c.post("/api/v1/subscriptions", json={"email": "nope", "region": "uttarakhand"}).status_code == 422
    assert c.post("/api/v1/subscriptions", json={"email": "a@b.in", "region": "uttarakhand", "district": "Atlantis"}).status_code == 404
    assert c.post("/api/v1/subscriptions", json={"email": "a@b.in", "region": "odisha"}).status_code == 409
    monkeypatch.delenv("AGNIMARG_SMTP_HOST")
    assert c.post("/api/v1/subscriptions", json={"email": "a@b.in", "region": "uttarakhand"}).status_code == 503


def test_webhook_registration_needs_official_and_public_https(env, monkeypatch):
    c, _ = env
    body = {"url": "https://hooks.example.org/a"}
    assert c.post("/api/v1/regions/uttarakhand/webhooks", json=body).status_code == 401
    assert c.post("/api/v1/regions/uttarakhand/webhooks", json=body, headers=login(c, "viewer")).status_code == 403
    h = login(c)
    assert c.post("/api/v1/regions/uttarakhand/webhooks", json={"url": "http://x.org"}, headers=h).status_code == 422
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("10.1.1.1"))
    assert c.post("/api/v1/regions/uttarakhand/webhooks", json=body, headers=h).status_code == 422
    monkeypatch.setattr(socket, "getaddrinfo", fake_dns("93.184.216.34"))
    assert c.post("/api/v1/regions/uttarakhand/webhooks", json=body, headers=h).status_code == 201


def test_alert_requires_official_and_verified_incident_then_delivers(env):
    c, sent = env
    h = login(c)
    c.post("/api/v1/regions/uttarakhand/webhooks", json={"url": "https://hooks.example.org/a"}, headers=h)
    lat, lon = sample_cell_point()
    c.post("/api/v1/regions/uttarakhand/incidents/ingest", headers=h, json={"detections": [{"lat": lat, "lon": lon, "ts": time.time(), "satellite": "N"}]})
    iid = c.get("/api/v1/regions/uttarakhand/incidents/queue", headers=h).json()["incidents"][0]["id"]
    assert c.post(f"/api/v1/incidents/{iid}/alert", json={}, headers=h).status_code == 409           # not verified yet
    c.post(f"/api/v1/incidents/{iid}/status", json={"status": "verified"}, headers=h)
    assert c.post(f"/api/v1/incidents/{iid}/alert", json={}).status_code == 401
    assert c.post(f"/api/v1/incidents/{iid}/alert", json={}, headers=login(c, "viewer")).status_code == 403
    assert c.post(f"/api/v1/incidents/{iid}/alert", json={"severity": "Apocalyptic"}, headers=h).status_code == 422
    r = c.post(f"/api/v1/incidents/{iid}/alert", json={"severity": "Extreme"}, headers=h)
    assert r.status_code == 201 and r.json()["delivery"]["webhook"] == {"sent": 1, "failed": 0}
    assert sent["webhook"][0][1]["severity"] == "Extreme"
    aid = r.json()["id"]
    cap_xml = c.get(f"/api/v1/alerts/{aid}/cap.xml")
    assert cap_xml.headers["content-type"].startswith("application/cap+xml") and ET.fromstring(cap_xml.text.split("\n", 1)[1])
    assert c.get("/api/v1/alerts/zzz/cap.xml").status_code == 404
    assert [a["id"] for a in c.get("/api/v1/regions/uttarakhand/alerts").json()["alerts"]] == [aid]
    atom = c.get("/api/v1/regions/uttarakhand/alerts.atom")
    assert aid in atom.text and ET.fromstring(atom.text.split("\n", 1)[1])


def test_one_failing_channel_does_not_block_others(env, monkeypatch):
    c, sent = env
    h = login(c)
    c.post("/api/v1/regions/uttarakhand/webhooks", json={"url": "https://hooks.example.org/a"}, headers=h)
    notify.subscribe(ia._db(), "email", "x@y.in", "uttarakhand", None, confirmed=True)
    def boom(to, s, b): raise RuntimeError("smtp down")
    monkeypatch.setitem(notify.TRANSPORTS, "email", boom)
    iid = verified_incident(c, h)
    d = c.post(f"/api/v1/incidents/{iid}/alert", json={}, headers=h).json()["delivery"]
    assert d["email"] == {"sent": 0, "failed": 1} and d["webhook"]["sent"] == 1


def test_bulletin_and_burning_advice_endpoints(env, monkeypatch):
    c, _ = env
    ia._danger_cache.clear()
    from datetime import datetime
    today = datetime.now(web_ist()).strftime("%Y-%m-%d")
    monkeypatch.setattr(ia.danger, "fetch", lambda lat, lon, **k: [day(today, "extreme", 90)])
    b = c.get("/api/v1/regions/uttarakhand/bulletin").json()
    assert "extreme" in b["headline"] and b["rows"] and b["warnings"]
    a = c.get("/api/v1/regions/uttarakhand/burning-advice?district=Almora").json()
    assert a["class"] == "extreme" and "Do not burn anything" in a["advice"] and a["disclaimer"]


def web_ist():
    import web_api
    return web_api.IST


def test_signup_is_rate_limited(env):
    import ratelimit
    c, _ = env
    ratelimit._hits.clear()
    codes = [c.post("/api/v1/subscriptions", json={"email": f"u{i}@x.in", "region": "uttarakhand"}).status_code for i in range(6)]
    assert codes[:4] == [202] * 4 and 429 in codes[4:]
    ratelimit._hits.clear()
