"""Per-simulation storage (replaces the old single global `_LAST_SIM`).

Why: with one global slot, any visitor calling /api/simulate overwrote what an
authority was about to approve. Now every simulation gets an id, approval must
name that id, and approvals expire. In memory only: fine for localhost/demo;
move to the database when hosted (docs/BACKEND_PLAN.md, P3).
"""
import threading
import time
import uuid
from collections import OrderedDict

from sqlalchemy import delete, insert, select, update

import db
import store
from models import simulations as T

MAX_SIMULATIONS = 50
APPROVAL_WINDOW_SECONDS = 30 * 60

_lock = threading.Lock()
_store: "OrderedDict[str, dict]" = OrderedDict()


def _persistent():
    """The database engine when DATABASE_URL is set (simulations then survive restarts and work across workers)."""
    eng = db.engine()
    if eng is not None:
        store.ensure_tables(eng)
    return eng


def _row(r) -> dict:
    return {"id": r.id, "signed": r.signed, "result": r.result, "created_by": r.created_by,
            "generated_at": r.created_at, "approved_by": r.approved_by}


def create(signed: dict, result: dict, created_by: str) -> str:
    sim_id = uuid.uuid4().hex[:12]
    eng = _persistent()
    if eng is not None:
        with eng.begin() as conn:
            conn.execute(insert(T).values(id=sim_id, created_by=created_by, created_at=time.time(), signed=signed, result=result))
            conn.execute(delete(T).where(T.c.created_at < time.time() - 24 * 3600))   # keep one day
        return sim_id
    with _lock:
        _store[sim_id] = {
            "id": sim_id, "signed": signed, "result": result,
            "created_by": created_by, "generated_at": time.time(), "approved_by": None,
        }
        while len(_store) > MAX_SIMULATIONS:
            _store.popitem(last=False)
    return sim_id


def get(sim_id: str) -> dict | None:
    eng = _persistent()
    if eng is not None:
        with eng.connect() as conn:
            r = conn.execute(select(T).where(T.c.id == sim_id)).first()
        return _row(r) if r else None
    with _lock:
        return _store.get(sim_id)


def latest() -> dict | None:
    eng = _persistent()
    if eng is not None:
        with eng.connect() as conn:
            r = conn.execute(select(T).order_by(T.c.created_at.desc()).limit(1)).first()
        return _row(r) if r else None
    with _lock:
        return next(reversed(_store.values()), None)


def is_expired(sim: dict, now: float | None = None) -> bool:
    return (now or time.time()) - sim["generated_at"] > APPROVAL_WINDOW_SECONDS


def approve(sim_id: str, username: str) -> str:
    """Returns 'ok', 'unknown', 'expired' or 'already_approved'. Check-and-set is atomic (one UPDATE in the database,
    one lock in memory), so two simultaneous approvals cannot both succeed."""
    eng = _persistent()
    if eng is not None:
        with eng.begin() as conn:
            r = conn.execute(select(T).where(T.c.id == sim_id)).first()
            if r is None:
                return "unknown"
            if is_expired({"generated_at": r.created_at}):
                return "expired"
            won = conn.execute(update(T).where(T.c.id == sim_id, T.c.approved_by.is_(None))
                               .values(approved_by=username, approved_at=time.time())).rowcount
            return "ok" if won == 1 else "already_approved"
    with _lock:
        sim = _store.get(sim_id)
        if sim is None:
            return "unknown"
        if is_expired(sim):
            return "expired"
        if sim["approved_by"] is not None:
            return "already_approved"
        sim["approved_by"] = username
        return "ok"


def clear() -> None:
    eng = _persistent()
    if eng is not None:
        with eng.begin() as conn:
            conn.execute(delete(T))
        return
    with _lock:
        _store.clear()
