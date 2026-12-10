"""Field reports: fires seen on the ground by forest staff (docs/WEBSITE.md, 4.2).

SQLite file for the local demo, PostgreSQL when DATABASE_URL is set (see store.py). Every write also goes to the
audit log (done by the caller). `db_path` is only used for the SQLite case."""
from __future__ import annotations

import time

from sqlalchemy import insert, select, update

import store
from models import field_reports as T

SIZES = ["spot (< 1 ha)", "small (1-10 ha)", "large (> 10 ha)", "unknown"]
VERDICTS = ["confirmed", "not a fire"]
REVIEW_STATUSES = ["checked", "rejected"]

_COLUMNS = ["id", "created_at", "reporter", "role", "fire_time", "lat", "lon", "district", "size_class",
            "detection_ref", "detection_verdict", "note", "photo_file", "status", "reviewed_by",
            "reviewed_at", "review_note"]


def _row(r) -> dict:
    return {c: getattr(r, c) for c in _COLUMNS}


def add(db_path: str, **r) -> int:
    with store.engine_for(db_path).begin() as conn:
        res = conn.execute(insert(T).values(
            created_at=time.time(), reporter=r["reporter"], role=r["role"], fire_time=r["fire_time"], lat=r["lat"],
            lon=r["lon"], district=r["district"], size_class=r["size_class"], detection_ref=r.get("detection_ref"),
            detection_verdict=r.get("detection_verdict"), note=r.get("note", ""), photo_file=r.get("photo_file")))
        return int(res.inserted_primary_key[0])


def get(db_path: str, report_id: int) -> dict | None:
    with store.engine_for(db_path).connect() as conn:
        row = conn.execute(select(T).where(T.c.id == report_id)).first()
    return _row(row) if row else None


def list_reports(db_path: str, district: str | None = None, since: float | None = None, limit: int = 500) -> list[dict]:
    q = select(T)
    if district:
        q = q.where(T.c.district == district)
    if since is not None:
        q = q.where(T.c.created_at >= since)
    q = q.order_by(T.c.id.desc()).limit(int(limit))
    with store.engine_for(db_path).connect() as conn:
        return [_row(r) for r in conn.execute(q).all()]


def review(db_path: str, report_id: int, status: str, reviewer: str, note: str) -> bool:
    if status not in REVIEW_STATUSES:
        raise ValueError(f"status must be one of {REVIEW_STATUSES}")
    with store.engine_for(db_path).begin() as conn:
        res = conn.execute(update(T).where(T.c.id == report_id).values(
            status=status, reviewed_by=reviewer, reviewed_at=time.time(), review_note=note))
        return res.rowcount == 1
