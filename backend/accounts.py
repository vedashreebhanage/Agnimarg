"""User accounts stored in the database: registration, email confirmation, password reset, lockout, session revocation, admin changes.

Rules (each tested):
- Self-registration only ever creates a `citizen`. Higher roles are given by an authority.
- Passwords: scrypt (auth.hash_password); at least 10 characters, not a common password, not containing the username.
- Emailed tokens are random, stored only as a hash, single use, and expire (confirm 24 h, reset 1 h).
- Eight wrong passwords lock the account for 15 minutes. Unknown users and wrong passwords cost the same time and give the same answer.
- Logout revokes that session; disabling a user or changing their role invalidates their existing tokens.
- Email confirmation is required only when SMTP is configured (otherwise nobody could confirm); the API says which mode it is in."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

import auth
import store
from models import revoked_sessions as RS, user_tokens as UT, users as U

ROLES = ("citizen", "viewer", "field_staff", "official", "authority")
STATUSES = ("pending", "active", "disabled")
USERNAME_RE = re.compile(r"^[a-z0-9_]{3,30}$")
MAX_FAILS, LOCK_SECONDS = 8, 15 * 60
CONFIRM_TTL, RESET_TTL = 24 * 3600, 3600
COMMON = {"password", "password1", "password123", "1234567890", "12345678910", "qwertyuiop", "iloveyou123", "letmein1234",
          "welcome1234", "admin12345", "agnimarg123", "abcdefghij", "0123456789", "passw0rd123"}


class AccountError(ValueError):
    pass


def _path() -> str:
    import web_api
    return web_api.settings()["database"]


def _eng():
    return store.engine_for(_path())


def email_confirmation_required() -> bool:
    return bool(os.environ.get("AGNIMARG_SMTP_HOST"))


def check_password(password: str, username: str = "") -> None:
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        raise AccountError("Password must be 10 to 128 characters.")
    low = password.lower()
    if low in COMMON or len(set(low)) < 4:
        raise AccountError("That password is too easy to guess.")
    if username and username in low:
        raise AccountError("Password must not contain your username.")


def check_username(username: str) -> None:
    if not USERNAME_RE.match(username or ""):
        raise AccountError("Username must be 3 to 30 characters: lowercase letters, digits, underscore.")
    if username in auth.USERS:
        raise AccountError("That username is taken.")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_token(conn, username: str, purpose: str, ttl: int) -> str:
    conn.execute(delete(UT).where(UT.c.username == username, UT.c.purpose == purpose))     # newest link only
    token = secrets.token_urlsafe(32)
    conn.execute(insert(UT).values(token_hash=_hash_token(token), username=username, purpose=purpose, expires_at=time.time() + ttl))
    return token


def _consume(conn, token: str, purpose: str) -> str | None:
    """Returns the username if the token is valid and unused, and marks it used (atomically)."""
    h, now = _hash_token(token), time.time()
    row = conn.execute(select(UT).where(UT.c.token_hash == h, UT.c.purpose == purpose)).first()
    if row is None or row.used_at is not None or row.expires_at < now:
        return None
    won = conn.execute(update(UT).where(UT.c.token_hash == h, UT.c.used_at.is_(None)).values(used_at=now)).rowcount
    return row.username if won == 1 else None


# ---------------------------------------------------------------- registration and confirmation
def register(username: str, email: str, password: str) -> dict:
    """Returns {'username', 'status', 'confirm_token'|None}. Raises AccountError on bad input or duplicates."""
    username, email = (username or "").strip().lower(), (email or "").strip().lower()
    check_username(username)
    check_password(password, username)
    needs_confirm = email_confirmation_required()
    try:
        with _eng().begin() as c:
            c.execute(insert(U).values(username=username, email=email, password_hash=auth.hash_password(password), role="citizen",
                                       status="pending" if needs_confirm else "active", prefs={"districts": [], "language": "en"},
                                       created_at=time.time()))
            token = _new_token(c, username, "confirm", CONFIRM_TTL) if needs_confirm else None
    except IntegrityError:
        raise AccountError("That username or email is already registered.")
    return {"username": username, "status": "pending" if needs_confirm else "active", "confirm_token": token}


def confirm(token: str) -> bool:
    with _eng().begin() as c:
        user = _consume(c, token, "confirm")
        if user is None:
            return False
        c.execute(update(U).where(U.c.username == user, U.c.status == "pending").values(status="active"))
    return True


# ---------------------------------------------------------------- password reset
def start_reset(email: str) -> tuple[str, str] | None:
    """Returns (email, token) if the address belongs to an active or pending account, else None (the caller answers the same either way)."""
    with _eng().begin() as c:
        u = c.execute(select(U).where(U.c.email == (email or "").strip().lower())).first()
        if u is None or u.status == "disabled":
            return None
        return u.email, _new_token(c, u.username, "reset", RESET_TTL)


def finish_reset(token: str, new_password: str) -> bool:
    with _eng().begin() as c:
        row = c.execute(select(UT).where(UT.c.token_hash == _hash_token(token), UT.c.purpose == "reset")).first()
        if row is None:
            return False
        check_password(new_password, row.username)               # validate BEFORE the token is spent
        user = _consume(c, token, "reset")
        if user is None:
            return False
        c.execute(update(U).where(U.c.username == user).values(password_hash=auth.hash_password(new_password), failed_logins=0,
                                                              locked_until=None))
        c.execute(update(U).where(U.c.username == user, U.c.status == "pending").values(status="active"))
    return True


# ---------------------------------------------------------------- login hooks (installed into auth.py)
def _lookup(username: str) -> dict | None:
    with _eng().connect() as c:
        u = c.execute(select(U).where(U.c.username == username)).first()
    if u is None or u.status != "active":
        return None
    if u.locked_until and u.locked_until > time.time():
        raise auth.AccountLocked(username)
    return {"password_hash": u.password_hash, "role": u.role}


def _record_failure(username: str) -> None:
    with _eng().begin() as c:
        n = (c.execute(select(U.c.failed_logins).where(U.c.username == username)).scalar() or 0) + 1
        vals = {"failed_logins": n}
        if n >= MAX_FAILS:
            vals |= {"failed_logins": 0, "locked_until": time.time() + LOCK_SECONDS}
        c.execute(update(U).where(U.c.username == username).values(**vals))


def _record_success(username: str) -> None:
    with _eng().begin() as c:
        c.execute(update(U).where(U.c.username == username).values(failed_logins=0, locked_until=None, last_login=time.time()))


_lookup.record_failure = _record_failure
_lookup.record_success = _record_success


def _rejected(payload: dict) -> bool:
    """True if this token must no longer work: logged out, user disabled/removed, or role changed since it was issued."""
    name = payload.get("username")
    sid = payload.get("sid")
    try:
        with _eng().connect() as c:
            if sid and c.execute(select(RS.c.sid).where(RS.c.sid == sid)).first():
                return True
            if name in auth.USERS:
                return False
            u = c.execute(select(U.c.status, U.c.role).where(U.c.username == name)).first()
    except Exception:
        return False                       # never lock everyone out because the revocation store is unreachable
    return u is None or u.status != "active" or u.role != payload.get("role")


def install_hooks() -> None:
    auth._user_lookup = _lookup
    auth._token_rejected = _rejected


def revoke_session(payload: dict) -> None:
    if not payload.get("sid"):
        return
    with _eng().begin() as c:
        c.execute(delete(RS).where(RS.c.expires_at < time.time()))
        try:
            c.execute(insert(RS).values(sid=payload["sid"], expires_at=payload.get("expires_at", time.time() + auth.TOKEN_TTL_SECONDS)))
        except IntegrityError:
            pass


# ---------------------------------------------------------------- profile and admin
def _public(u) -> dict:
    return {"username": u.username, "email": u.email, "role": u.role, "status": u.status, "created_at": u.created_at, "last_login": u.last_login}


def get_profile(username: str) -> dict | None:
    if username in auth.USERS:
        return {"username": username, "email": None, "role": auth.USERS[username]["role"], "status": "active", "prefs": {"districts": [], "language": "en"}}
    with _eng().connect() as c:
        u = c.execute(select(U).where(U.c.username == username)).first()
    return None if u is None else _public(u) | {"prefs": u.prefs}


def set_prefs(username: str, districts: list[str], language: str) -> None:
    with _eng().begin() as c:
        c.execute(update(U).where(U.c.username == username).values(prefs={"districts": districts[:20], "language": language}))


def list_users() -> list[dict]:
    with _eng().connect() as c:
        return [_public(u) for u in c.execute(select(U).order_by(U.c.created_at.desc())).all()]


def create_user(username: str, email: str, password: str, role: str) -> None:
    if role not in ROLES:
        raise AccountError(f"Role must be one of: {', '.join(ROLES)}.")
    username, email = username.strip().lower(), email.strip().lower()
    check_username(username)
    check_password(password, username)
    try:
        with _eng().begin() as c:
            c.execute(insert(U).values(username=username, email=email, password_hash=auth.hash_password(password), role=role,
                                       status="active", prefs={"districts": [], "language": "en"}, created_at=time.time()))
    except IntegrityError:
        raise AccountError("That username or email is already registered.")


def _active_authorities(c, excluding: str | None = None) -> int:
    n = sum(1 for name, u in auth.USERS.items() if u["role"] == "authority" and name != excluding)
    q = select(func.count()).select_from(U).where(U.c.role == "authority", U.c.status == "active")
    if excluding:
        q = q.where(U.c.username != excluding)
    return n + (c.execute(q).scalar() or 0)


def update_user(actor: str, username: str, role: str | None, status: str | None) -> bool:
    if role is not None and role not in ROLES:
        raise AccountError(f"Role must be one of: {', '.join(ROLES)}.")
    if status is not None and status not in ("active", "disabled"):
        raise AccountError("Status must be active or disabled.")
    if username == actor:
        raise AccountError("You cannot change your own role or status.")
    with _eng().begin() as c:
        u = c.execute(select(U).where(U.c.username == username)).first()
        if u is None:
            return False
        losing = u.role == "authority" and u.status == "active" and (role not in (None, "authority") or status == "disabled")
        if losing and _active_authorities(c, excluding=username) == 0:
            raise AccountError("There must always be at least one active authority.")
        vals = {k: v for k, v in (("role", role), ("status", status)) if v is not None}
        if vals:
            c.execute(update(U).where(U.c.username == username).values(**vals))
    return True
