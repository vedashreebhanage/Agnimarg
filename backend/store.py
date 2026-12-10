"""Engine selection for application data (audit log, field reports, simulations).

DATABASE_URL set  -> PostgreSQL (tables come from Alembic migrations; create_all is a no-op safety net).
DATABASE_URL unset -> a SQLite file at the path the caller gives (local demo and the existing tests)."""
import os
import threading

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

import db
from models import metadata

_lock = threading.Lock()
_sqlite: dict[str, Engine] = {}
_ready: set[str] = set()


def engine_for(sqlite_path: str) -> Engine:
    shared = db.engine()
    key = "pg:" + str(shared.url.render_as_string(hide_password=True)) if shared is not None else "sqlite:" + os.path.abspath(sqlite_path)
    with _lock:
        if shared is not None:
            eng = shared
        else:
            if key not in _sqlite:
                os.makedirs(os.path.dirname(os.path.abspath(sqlite_path)), exist_ok=True)
                _sqlite[key] = create_engine(f"sqlite:///{os.path.abspath(sqlite_path)}")
            eng = _sqlite[key]
        if key not in _ready:
            metadata.create_all(eng, checkfirst=True)
            if eng.dialect.name == "sqlite":
                _add_missing_columns(eng)
            _ready.add(key)
    return eng


def reset_for_tests() -> None:
    with _lock:
        for e in _sqlite.values():
            e.dispose()
        _sqlite.clear()
        _ready.clear()


def _add_missing_columns(eng: Engine) -> None:
    """SQLite files made by older versions lack newer (nullable) columns, e.g. the audit hash chain. Add them in place."""
    insp = inspect(eng)
    with eng.begin() as conn:
        for table in metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    if not col.nullable and col.server_default is None:
                        raise RuntimeError(f"cannot add required column {table.name}.{col.name} to an existing SQLite file")
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(eng.dialect)}'))


def ensure_tables(eng: Engine) -> None:
    """Create any missing application tables on an engine (no-op once done; PostgreSQL gets them from Alembic)."""
    key = "ensure:" + eng.url.render_as_string(hide_password=True)
    with _lock:
        if key not in _ready:
            metadata.create_all(eng, checkfirst=True)
            _ready.add(key)
