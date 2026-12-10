"""Account endpoints: register, confirm, forgot/reset, me, logout, preferences, and authority-only user administration."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

import accounts
import audit
import auth
import notify
import web_api

accounts.install_hooks()
router = APIRouter(prefix="/api/v1")


def _who(authorization: str | None) -> dict:
    return web_api._identity(authorization)


def _authority(authorization: str | None) -> dict:
    who = _who(authorization)
    if who["role"] != "authority":
        raise HTTPException(403, "Only an authority can manage users.")
    return who


def _send(to: str, subject: str, body: str) -> bool:
    try:
        notify.TRANSPORTS["email"](to, subject, body)
        return True
    except Exception:
        return False


class RegisterBody(BaseModel):
    username: str = Field(max_length=30)
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


@router.post("/auth/register", status_code=201)
def register(body: RegisterBody, request: Request):
    """Public sign-up. Always creates a citizen account; an authority can give a higher role later."""
    if not notify.valid_email(body.email):
        raise HTTPException(422, "That does not look like an email address.")
    try:
        r = accounts.register(body.username, body.email, body.password)
    except accounts.AccountError as e:
        raise HTTPException(422 if "taken" not in str(e) and "registered" not in str(e) else 409, str(e))
    if r["confirm_token"]:
        link = f"{str(request.base_url).rstrip('/')}/api/v1/auth/confirm?token={r['confirm_token']}"
        _send(body.email, "Confirm your AGNIMARG account", f"Open this link to activate your account:\n\n{link}\n\nIf you did not sign up, ignore this message.")
    audit.record("user_registered", actor=r["username"], details={"status": r["status"]})
    return {"username": r["username"], "status": r["status"], "email_confirmation_required": r["status"] == "pending"}


@router.get("/auth/confirm", response_class=HTMLResponse)
def confirm(token: str):
    if not accounts.confirm(token):
        raise HTTPException(404, "This link is not valid or has expired.")
    return "<p>Your account is active. You can sign in now.</p>"


class ForgotBody(BaseModel):
    email: str = Field(max_length=254)


@router.post("/auth/forgot", status_code=202)
def forgot(body: ForgotBody, request: Request):
    """Always answers the same, whether or not the address has an account."""
    if notify.valid_email(body.email):
        found = accounts.start_reset(body.email)
        if found:
            link = f"{str(request.base_url).rstrip('/')}/reset-password?token={found[1]}"
            _send(found[0], "Reset your AGNIMARG password", f"Use this link within one hour:\n\n{link}\n\nIf you did not ask, ignore this message.")
    return {"status": "if that address has an account, a reset link has been sent"}


class ResetBody(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=128)


@router.post("/auth/reset")
def reset(body: ResetBody):
    try:
        ok = accounts.finish_reset(body.token, body.password)
    except accounts.AccountError as e:
        raise HTTPException(422, str(e))
    if not ok:
        raise HTTPException(400, "This reset link is not valid or has expired.")
    audit.record("password_reset", actor="(by emailed link)", details={})
    return {"status": "password changed"}


@router.get("/auth/me")
def me(authorization: str | None = Header(default=None)):
    who = _who(authorization)
    p = accounts.get_profile(who["username"])
    if p is None:
        raise HTTPException(401, "Please sign in again.")
    return p | {"session_expires_at": who.get("expires_at")}


@router.post("/auth/logout")
def logout(authorization: str | None = Header(default=None)):
    who = _who(authorization)
    accounts.revoke_session(who)
    audit.record("logout", actor=who["username"], details={})
    return {"status": "signed out"}


class PrefsBody(BaseModel):
    districts: list[str] = Field(default_factory=list, max_length=20)
    language: str = Field(default="en", pattern="^(en|hi)$")


@router.put("/auth/me/prefs")
def set_prefs(body: PrefsBody, authorization: str | None = Header(default=None)):
    who = _who(authorization)
    if who["username"] in auth.USERS:
        raise HTTPException(409, "Built-in demo accounts cannot save preferences.")
    known = {f["properties"]["district"] for f in web_api._load("districts")["features"]}
    if any(d not in known for d in body.districts):
        raise HTTPException(422, "Unknown district in the list.")
    accounts.set_prefs(who["username"], body.districts, body.language)
    return {"districts": body.districts, "language": body.language}


# ---------------------------------------------------------------- administration (authority only)
@router.get("/admin/users")
def admin_users(authorization: str | None = Header(default=None)):
    _authority(authorization)
    return {"users": accounts.list_users()}


class NewUser(BaseModel):
    username: str = Field(max_length=30)
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)
    role: str


@router.post("/admin/users", status_code=201)
def admin_create(body: NewUser, authorization: str | None = Header(default=None)):
    who = _authority(authorization)
    if not notify.valid_email(body.email):
        raise HTTPException(422, "That does not look like an email address.")
    try:
        accounts.create_user(body.username, body.email, body.password, body.role)
    except accounts.AccountError as e:
        raise HTTPException(409 if "registered" in str(e) or "taken" in str(e) else 422, str(e))
    audit.record("user_created", actor=who["username"], details={"user": body.username.lower(), "role": body.role})
    return {"username": body.username.lower(), "role": body.role}


class UserPatch(BaseModel):
    role: str | None = None
    status: str | None = None


@router.patch("/admin/users/{username}")
def admin_update(username: str, body: UserPatch, authorization: str | None = Header(default=None)):
    who = _authority(authorization)
    try:
        found = accounts.update_user(who["username"], username, body.role, body.status)
    except accounts.AccountError as e:
        raise HTTPException(409 if "authority" in str(e) or "your own" in str(e) else 422, str(e))
    if not found:
        raise HTTPException(404, "No such user.")
    audit.record("user_updated", actor=who["username"], details={"user": username, "role": body.role, "status": body.status})
    return {"username": username, "role": body.role, "status": body.status}
