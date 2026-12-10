"""Accounts gate: registration rules, email confirmation, reset, lockout, logout, role changes, admin safety, citizen reports."""
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update

import accounts
import auth
import notify
import ratelimit
import store
import web_api
from models import user_tokens as UT, users as U
from test_phase2 import client as _client, sample_cell_point  # noqa: F401

STRONG = "correct-horse-battery"


@pytest.fixture()
def env(_client, monkeypatch):
    mails = []
    monkeypatch.delenv("AGNIMARG_SMTP_HOST", raising=False)
    monkeypatch.setitem(notify.TRANSPORTS, "email", lambda to, s, b: mails.append((to, s, b)))
    return _client, mails


def call(c, method, url, **kw):
    ratelimit._hits.clear()
    return getattr(c, method)(url, **kw)


def register(c, user="rahul_k", email=None, pw=STRONG):
    return call(c, "post", "/api/v1/auth/register", json={"username": user, "email": email or f"{user.replace(' ', '')}@example.org", "password": pw})


def login(c, user="rahul_k", pw=STRONG):
    return call(c, "post", "/api/login", json={"username": user, "password": pw})


def bearer(c, user="rahul_k", pw=STRONG):
    r = login(c, user, pw)
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def demo(c, name):
    return bearer(c, name, auth._DEMO_PASSWORDS[name][0])


def link_token(mails, i=-1):
    return mails[i][2].split("token=")[1].split()[0].strip()


# ---- registration rules
def test_register_creates_active_citizen_without_smtp_and_can_login(env):
    c, _ = env
    r = register(c)
    assert r.status_code == 201 and r.json() == {"username": "rahul_k", "status": "active", "email_confirmation_required": False}
    assert login(c).json()["role"] == "citizen"


def test_cannot_register_a_higher_role(env):
    c, _ = env
    call(c, "post", "/api/v1/auth/register", json={"username": "sneaky", "email": "s@example.org", "password": STRONG, "role": "authority"})
    assert login(c, "sneaky").json()["role"] == "citizen"


@pytest.mark.parametrize("user,pw,msg", [("ab", STRONG, "Username"), ("Has Space", STRONG, "Username"), ("x" * 31, STRONG, "Username"),
                                         ("okname", "short", "10 to 128"), ("okname", "password123", "too easy"), ("okname", "aaaaaaaaaaaa", "too easy"),
                                         ("okname", "xx-okname-xx-yy", "username")])
def test_bad_registrations_rejected(env, user, pw, msg):
    c, _ = env
    r = register(c, user, pw=pw)
    assert r.status_code == 422 and msg.lower() in str(r.json()["detail"]).lower() or "30" in str(r.json()["detail"])


def test_duplicates_and_reserved_names(env):
    c, _ = env
    assert register(c).status_code == 201
    assert register(c).status_code == 409                                                     # same username
    assert register(c, "other_one", email="rahul_k@example.org").status_code == 409           # same email
    assert register(c, "authority1").status_code == 409                                       # demo/built-in names are reserved
    assert register(c, "bademail", email="not-an-email").status_code == 422


def test_password_is_hashed_and_never_returned(env):
    c, _ = env
    register(c)
    with store.engine_for(web_api.settings()["database"]).connect() as conn:
        h = conn.execute(select(U.c.password_hash)).scalar()
    assert h.startswith("scrypt$") and STRONG not in h
    h = bearer(c)
    assert "password" not in str(c.get("/api/v1/auth/me", headers=h).json()).lower()


# ---- email confirmation
def test_confirmation_required_when_smtp_configured(env, monkeypatch):
    c, mails = env
    monkeypatch.setenv("AGNIMARG_SMTP_HOST", "smtp.test")
    r = register(c)
    assert r.json()["status"] == "pending" and r.json()["email_confirmation_required"]
    assert login(c).status_code == 401                                          # cannot sign in until confirmed
    tok = link_token(mails)
    assert call(c, "get", f"/api/v1/auth/confirm?token={tok}").status_code == 200
    assert login(c).status_code == 200
    assert call(c, "get", f"/api/v1/auth/confirm?token={tok}").status_code == 404   # single use
    with store.engine_for(web_api.settings()["database"]).connect() as conn:
        stored = conn.execute(select(UT.c.token_hash)).scalars().all()
    assert tok not in stored and all(len(h) == 64 for h in stored)             # only a hash is kept


def test_expired_confirmation_link_is_rejected(env, monkeypatch):
    c, mails = env
    monkeypatch.setenv("AGNIMARG_SMTP_HOST", "smtp.test")
    register(c)
    with store.engine_for(web_api.settings()["database"]).begin() as conn:
        conn.execute(update(UT).values(expires_at=time.time() - 1))
    assert call(c, "get", f"/api/v1/auth/confirm?token={link_token(mails)}").status_code == 404


# ---- forgot and reset
def test_forgot_answers_the_same_for_unknown_addresses(env):
    c, mails = env
    register(c)
    a = call(c, "post", "/api/v1/auth/forgot", json={"email": "rahul_k@example.org"})
    n = len(mails)
    b = call(c, "post", "/api/v1/auth/forgot", json={"email": "nobody@example.org"})
    assert a.status_code == b.status_code == 202 and a.json() == b.json() and len(mails) == n


def test_reset_flow_single_use_and_old_password_stops_working(env):
    c, mails = env
    register(c)
    call(c, "post", "/api/v1/auth/forgot", json={"email": "rahul_k@example.org"})
    tok = link_token(mails)
    assert call(c, "post", "/api/v1/auth/reset", json={"token": tok, "password": "short"}).status_code == 422      # weak: token not burned
    assert call(c, "post", "/api/v1/auth/reset", json={"token": tok, "password": "a-brand-new-passphrase"}).status_code == 200
    assert login(c).status_code == 401 and login(c, pw="a-brand-new-passphrase").status_code == 200
    assert call(c, "post", "/api/v1/auth/reset", json={"token": tok, "password": "another-new-passphrase"}).status_code == 400
    assert call(c, "post", "/api/v1/auth/reset", json={"token": "bogus", "password": "another-new-passphrase"}).status_code == 400


def test_disabled_user_cannot_come_back_through_an_old_reset_link(env):
    c, mails = env
    register(c)
    call(c, "post", "/api/v1/auth/forgot", json={"email": "rahul_k@example.org"})
    tok = link_token(mails)
    call(c, "patch", "/api/v1/admin/users/rahul_k", json={"status": "disabled"}, headers=demo(c, "authority1"))
    call(c, "post", "/api/v1/auth/reset", json={"token": tok, "password": "a-brand-new-passphrase"})
    assert login(c, pw="a-brand-new-passphrase").status_code == 401


# ---- lockout
def test_lockout_after_repeated_failures_then_expires(env, monkeypatch):
    c, _ = env
    register(c)
    for _ in range(accounts.MAX_FAILS):
        assert login(c, pw="wrong-password-x").status_code == 401
    assert login(c).status_code == 423                                           # even the right password is refused while locked
    with store.engine_for(web_api.settings()["database"]).begin() as conn:
        conn.execute(update(U).values(locked_until=time.time() - 1))
    assert login(c).status_code == 200


def test_unknown_and_wrong_password_give_identical_answers(env):
    c, _ = env
    register(c)
    a, b = login(c, "nobody", "whatever-password"), login(c, "rahul_k", "whatever-password")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


# ---- sessions
def test_me_and_logout_revokes_only_that_session(env):
    c, _ = env
    register(c)
    h1, h2 = bearer(c), bearer(c)
    assert c.get("/api/v1/auth/me", headers=h1).json()["username"] == "rahul_k"
    assert call(c, "post", "/api/v1/auth/logout", headers=h1).status_code == 200
    assert c.get("/api/v1/auth/me", headers=h1).status_code == 401
    assert c.get("/api/v1/auth/me", headers=h2).status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 401


def test_prefs_roundtrip_and_validation(env):
    c, _ = env
    register(c)
    h = bearer(c)
    ok = call(c, "put", "/api/v1/auth/me/prefs", json={"districts": ["Almora"], "language": "hi"}, headers=h)
    assert ok.status_code == 200 and c.get("/api/v1/auth/me", headers=h).json()["prefs"] == {"districts": ["Almora"], "language": "hi"}
    assert call(c, "put", "/api/v1/auth/me/prefs", json={"districts": ["Atlantis"]}, headers=h).status_code == 422
    assert call(c, "put", "/api/v1/auth/me/prefs", json={"language": "fr"}, headers=h).status_code == 422
    assert call(c, "put", "/api/v1/auth/me/prefs", json={}, headers=demo(c, "citizen1")).status_code == 409


# ---- administration
def test_admin_endpoints_need_authority(env):
    c, _ = env
    for h in ({}, demo(c, "official1"), demo(c, "citizen1")):
        assert call(c, "get", "/api/v1/admin/users", headers=h).status_code in (401, 403)


def test_authority_creates_officials_and_role_change_invalidates_old_tokens(env):
    c, _ = env
    a = demo(c, "authority1")
    assert call(c, "post", "/api/v1/admin/users", headers=a, json={"username": "ofc_one", "email": "o@example.org", "password": STRONG, "role": "official"}).status_code == 201
    assert call(c, "post", "/api/v1/admin/users", headers=a, json={"username": "ofc_one", "email": "o2@example.org", "password": STRONG, "role": "official"}).status_code == 409
    assert call(c, "post", "/api/v1/admin/users", headers=a, json={"username": "bad_role", "email": "b@example.org", "password": STRONG, "role": "root"}).status_code == 422
    old = bearer(c, "ofc_one")
    assert call(c, "get", "/api/v1/regions/uttarakhand/incidents/queue", headers=old).status_code == 200
    assert call(c, "patch", "/api/v1/admin/users/ofc_one", headers=a, json={"role": "viewer"}).status_code == 200
    assert call(c, "get", "/api/v1/regions/uttarakhand/incidents/queue", headers=old).status_code == 401      # old token no longer valid
    assert bearer(c, "ofc_one") and call(c, "get", "/api/v1/regions/uttarakhand/incidents/queue", headers=bearer(c, "ofc_one")).status_code == 403
    users = call(c, "get", "/api/v1/admin/users", headers=a).json()["users"]
    assert users[0]["username"] == "ofc_one" and not any("password" in k for u in users for k in u)


def test_disabling_a_user_blocks_login_and_existing_tokens(env):
    c, _ = env
    register(c)
    h = bearer(c)
    a = demo(c, "authority1")
    assert call(c, "patch", "/api/v1/admin/users/rahul_k", headers=a, json={"status": "disabled"}).status_code == 200
    assert c.get("/api/v1/auth/me", headers=h).status_code == 401 and login(c).status_code == 401
    assert call(c, "patch", "/api/v1/admin/users/rahul_k", headers=a, json={"status": "active"}).status_code == 200
    assert login(c).status_code == 200


def test_authority_cannot_change_self_or_remove_the_last_authority(env, monkeypatch):
    c, _ = env
    a = demo(c, "authority1")
    assert call(c, "patch", "/api/v1/admin/users/authority1", headers=a, json={"role": "citizen"}).status_code == 409
    assert call(c, "patch", "/api/v1/admin/users/nobody", headers=a, json={"role": "viewer"}).status_code == 404
    call(c, "post", "/api/v1/admin/users", headers=a, json={"username": "auth_two", "email": "a2@example.org", "password": STRONG, "role": "authority"})
    monkeypatch.setattr(auth, "USERS", {k: v for k, v in auth.USERS.items() if v["role"] != "authority"})     # only auth_two remains
    other = bearer(c, "auth_two")
    call(c, "post", "/api/v1/admin/users", headers=other, json={"username": "auth_three", "email": "a3@example.org", "password": STRONG, "role": "authority"})
    assert call(c, "patch", "/api/v1/admin/users/auth_three", headers=other, json={"status": "disabled"}).status_code == 200   # another authority remains
    assert call(c, "patch", "/api/v1/admin/users/auth_three", headers=other, json={"status": "active"}).status_code == 200
    # now auth_two is demoted by auth_three, leaving auth_three; auth_three cannot demote itself and nobody else is left to do it
    third = bearer(c, "auth_three")
    assert call(c, "patch", "/api/v1/admin/users/auth_two", headers=third, json={"role": "viewer"}).status_code == 200
    assert call(c, "patch", "/api/v1/admin/users/auth_three", headers=third, json={"role": "viewer"}).status_code == 409


# ---- citizen reports
def report_form():
    lat, lon = sample_cell_point()
    t = (datetime.now(web_api.IST) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    return {"lat": lat, "lon": lon, "fire_time": t, "size_class": "unknown", "note": "smoke on the ridge"}


def test_citizen_can_report_but_only_sees_own_and_cannot_review(env):
    c, _ = env
    register(c)
    register(c, "second_user")
    h1, h2, off = bearer(c), bearer(c, "second_user"), demo(c, "official1")
    r = call(c, "post", "/api/v1/reports", data=report_form(), headers=h1)
    assert r.status_code == 200
    rid = r.json()["id"]
    assert [x["id"] for x in call(c, "get", "/api/v1/reports", headers=h1).json()["reports"]] == [rid]
    assert call(c, "get", "/api/v1/reports", headers=h2).json()["reports"] == []
    assert len(call(c, "get", "/api/v1/reports", headers=off).json()["reports"]) == 1
    assert call(c, "post", f"/api/v1/reports/{rid}/review", json={"status": "checked"}, headers=h1).status_code == 403
    assert call(c, "post", f"/api/v1/reports/{rid}/review", json={"status": "checked"}, headers=off).status_code == 200
    assert call(c, "get", f"/api/v1/reports/{rid}/photo", headers=h2).status_code == 404


def test_citizen_report_daily_limit(env):
    c, _ = env
    register(c)
    h = bearer(c)
    codes = [call(c, "post", "/api/v1/reports", data=report_form(), headers=h).status_code for _ in range(web_api.CITIZEN_REPORTS_PER_DAY + 1)]
    assert codes == [200] * web_api.CITIZEN_REPORTS_PER_DAY + [429]


def test_auth_endpoints_are_rate_limited(env):
    c, _ = env
    ratelimit._hits.clear()
    codes = [c.post("/api/v1/auth/forgot", json={"email": "x@example.org"}).status_code for _ in range(14)]
    assert codes[:10] == [202] * 10 and 429 in codes[10:]
    ratelimit._hits.clear()
