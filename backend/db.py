"""PostgreSQL / PostGIS connection (Phase 0). The app still runs without a database: until Phase 1 moves the
data over, everything keeps using its current storage. This module only connects and reports health."""
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

import settings

_engines: dict[str, Engine] = {}


def engine() -> Engine | None:
    url = settings.load().database_url
    if not url:
        return None
    if url not in _engines:
        if url.startswith("postgresql"):
            _engines[url] = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5,
                                          connect_args={"connect_timeout": 3})
        else:
            _engines[url] = create_engine(url, pool_pre_ping=True)
    return _engines[url]


def dispose_all() -> None:
    for e in _engines.values():
        e.dispose()
    _engines.clear()


def check() -> dict:
    """{'status': 'not_configured' | 'ok' | 'down', ...}. Never raises and never includes the URL or password."""
    eng = engine()
    if eng is None:
        return {"status": "not_configured"}
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
            info = {"status": "ok", "dialect": eng.dialect.name}
            if eng.dialect.name == "postgresql":
                try:
                    info["postgis"] = conn.execute(text("SELECT PostGIS_Version()")).scalar()
                except Exception:
                    conn.rollback()
                    info["postgis"] = None
            return info
    except Exception as e:
        return {"status": "down", "error": type(e).__name__}
