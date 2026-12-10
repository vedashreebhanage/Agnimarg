"""Start-up safety check: refuse to run in production with public demo secrets.

Set AGNIMARG_ENV=production on any hosted deployment. Locally (unset) the app
only warns, as before.
"""
import os

import auth
import sentinel


def is_production() -> bool:
    return os.environ.get("AGNIMARG_ENV", "").strip().lower() == "production"


def problems() -> list[str]:
    found = []
    if sentinel.USING_DEFAULT_SIGNING_KEY:
        found.append("AGNIMARG_SIGNING_KEY is not set (public demo default in use).")
    if auth.USING_DEFAULT_AUTH_SECRET:
        found.append("AGNIMARG_AUTH_SECRET is not set (public demo default in use).")
    if auth.USING_DEMO_USERS and os.environ.get("AGNIMARG_ALLOW_DEMO_USERS") != "1":
        found.append("Demo users with public passwords are enabled. Set AGNIMARG_USERS_FILE to a real user list, or set "
                     "AGNIMARG_ALLOW_DEMO_USERS=1 to accept the risk knowingly.")
    if is_production() and not os.environ.get("DATABASE_URL"):
        found.append("DATABASE_URL is not set: production must use PostgreSQL, not the local SQLite demo files.")
    return found


def enforce() -> None:
    """Raise RuntimeError in production if anything in problems() applies."""
    found = problems()
    if found and is_production():
        raise RuntimeError("Refusing to start in production:\n- " + "\n- ".join(found))


def simulate_requires_auth() -> bool:
    """/api/simulate needs a login in production, or when AGNIMARG_REQUIRE_AUTH_SIMULATE=1.
    Off by default so the open review demo keeps working."""
    return is_production() or os.environ.get("AGNIMARG_REQUIRE_AUTH_SIMULATE") == "1"
