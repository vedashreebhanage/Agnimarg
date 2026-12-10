"""Minimal username/password auth with signed session tokens.

Per the Prototype Plan doc's security table: "Authentication: Yes (basic)".
This replaces an earlier version of the demo where the dispatch-approval
endpoint simply trusted a client-supplied `role` field — anyone could call the
API directly with role="authority" and skip the login UI entirely. Now the
server derives role from a signed token it issued, not from client input.

Demo credentials are intentionally public (shown in the login form's
placeholder text) — this is a college-project demo, not a real security
boundary. Passwords are SHA-256 hashed rather than plaintext-compared mostly
to model the right shape of the check, not as a real production claim.
"""
import base64
import hashlib
import hmac
import json
import os
import time

_DEFAULT_AUTH_SECRET = "demo-only-not-for-production-auth-key"
AUTH_SECRET = os.environ.get("AGNIMARG_AUTH_SECRET", _DEFAULT_AUTH_SECRET).encode()
USING_DEFAULT_AUTH_SECRET = AUTH_SECRET == _DEFAULT_AUTH_SECRET.encode()
TOKEN_TTL_SECONDS = 2 * 60 * 60  # 2 hours — long enough for one review session


_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Salted scrypt (standard library, no extra install): 'scrypt$N$r$p$salt$hash', all printable."""
    salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), hash_hex)


# Deliberately public demo credentials (localhost only). Hashed at start-up with a random salt each run.
_DEMO_PASSWORDS = {
    "authority1": ("demo-authority-pass", "authority"),
    "citizen1": ("demo-citizen-pass", "citizen"),
    # Website roles (docs/WEBSITE.md, 4.2).
    "field1": ("demo-field-pass", "field_staff"),
    "official1": ("demo-official-pass", "official"),
    "viewer1": ("demo-viewer-pass", "viewer"),
}


def _load_users() -> tuple[dict, bool]:
    """Real users from the JSON file named by AGNIMARG_USERS_FILE, else the public demo users.
    File format: {"name": {"password_hash": "<hash_password output>", "role": "official"}}.
    Create a hash with:  python -c "import sys; sys.path.insert(0,'backend'); import auth; print(auth.hash_password('...'))"
    """
    path = os.environ.get("AGNIMARG_USERS_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            users = json.load(f)
        for name, u in users.items():
            if not str(u.get("password_hash", "")).startswith("scrypt$") or "role" not in u:
                raise ValueError(f"user {name!r} needs a scrypt password_hash and a role")
        return users, False
    return {n: {"password_hash": hash_password(pw), "role": role} for n, (pw, role) in _DEMO_PASSWORDS.items()}, True


USERS, USING_DEMO_USERS = _load_users()
DEMO_USERS = USERS   # old name, still used by tests and other modules
_DUMMY_HASH = hash_password("not-a-real-password")   # so unknown users cost the same time as wrong passwords

# What each role may do on the website. The prototype's "authority" counts as an official.
CAN_REPORT = {"field_staff", "official", "authority"}
CAN_REVIEW = {"official", "authority"}


def verify_credentials(username: str, password: str) -> dict | None:
    user = USERS.get(username)
    if user is None and _user_lookup is not None:
        user = _user_lookup(username)               # may raise AccountLocked
    ok = verify_password(password, user["password_hash"] if user else _DUMMY_HASH)
    if not user or not ok:
        if user is not None and _user_lookup is not None and username not in USERS and hasattr(_user_lookup, "record_failure"):
            _user_lookup.record_failure(username)
        return None
    if username not in USERS and _user_lookup is not None and hasattr(_user_lookup, "record_success"):
        _user_lookup.record_success(username)
    return {"username": username, "role": user["role"]}


# Hooks set by accounts.py so this module needs no database: database-backed users and token revocation.
_user_lookup = None          # (username) -> {"password_hash", "role"} | None, may raise AccountLocked
_token_rejected = None       # (payload) -> bool; True = revoked, user disabled, or role changed


class AccountLocked(Exception):
    pass


def issue_token(username: str, role: str) -> str:
    payload = {"username": username, "role": role, "issued_at": time.time(), "expires_at": time.time() + TOKEN_TTL_SECONDS,
               "sid": os.urandom(12).hex()}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    signature = hmac.new(AUTH_SECRET, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


def verify_token(token: str) -> dict | None:
    try:
        body, signature = token.split(".", 1)
    except ValueError:
        return None
    expected = hmac.new(AUTH_SECRET, body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode()))
    except (ValueError, json.JSONDecodeError):
        return None
    if payload.get("expires_at", 0) < time.time():
        return None
    if _token_rejected is not None and _token_rejected(payload):
        return None
    return payload
