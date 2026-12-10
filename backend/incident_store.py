"""Saving and loading incidents (SQLite demo or PostgreSQL, via store.py)."""
import time

from sqlalchemy import insert, select, update

import store
from models import incidents as T

COLS = [c.name for c in T.columns]


def _eng(path):
    return store.engine_for(path)


def _row(r) -> dict:
    return {c: getattr(r, c) for c in COLS}


def save_many(path: str, items: list[dict]) -> None:
    with _eng(path).begin() as conn:
        for it in items:
            vals = {c: it.get(c) for c in COLS}
            if conn.execute(select(T.c.id).where(T.c.id == it["id"])).first():
                conn.execute(update(T).where(T.c.id == it["id"]).values(**{k: v for k, v in vals.items() if k != "id"}))
            else:
                vals["updated_at"] = vals["updated_at"] or time.time()
                conn.execute(insert(T).values(**vals))


def open_incidents(path: str, region: str) -> list[dict]:
    with _eng(path).connect() as conn:
        return [_row(r) for r in conn.execute(select(T).where(T.c.region == region, T.c.status.in_(("new", "verified", "contained"))))]


def get(path: str, incident_id: str) -> dict | None:
    with _eng(path).connect() as conn:
        r = conn.execute(select(T).where(T.c.id == incident_id)).first()
    return _row(r) if r else None


def list_incidents(path: str, region: str, status: str | None = None, district: str | None = None, limit: int = 200) -> list[dict]:
    q = select(T).where(T.c.region == region)
    if status:
        q = q.where(T.c.status == status)
    if district:
        q = q.where(T.c.district == district)
    with _eng(path).connect() as conn:
        return [_row(r) for r in conn.execute(q.order_by(T.c.last_seen.desc()).limit(limit))]
