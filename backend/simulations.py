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

MAX_SIMULATIONS = 50
APPROVAL_WINDOW_SECONDS = 30 * 60

_lock = threading.Lock()
_store: "OrderedDict[str, dict]" = OrderedDict()


def create(signed: dict, result: dict, created_by: str) -> str:
    sim_id = uuid.uuid4().hex[:12]
    with _lock:
        _store[sim_id] = {
            "id": sim_id, "signed": signed, "result": result,
            "created_by": created_by, "generated_at": time.time(), "approved_by": None,
        }
        while len(_store) > MAX_SIMULATIONS:
            _store.popitem(last=False)
    return sim_id


def get(sim_id: str) -> dict | None:
    with _lock:
        return _store.get(sim_id)


def latest() -> dict | None:
    with _lock:
        return next(reversed(_store.values()), None)


def is_expired(sim: dict, now: float | None = None) -> bool:
    return (now or time.time()) - sim["generated_at"] > APPROVAL_WINDOW_SECONDS


def approve(sim_id: str, username: str) -> str:
    """Returns 'ok', 'unknown', 'expired' or 'already_approved'. Check-and-set under one lock."""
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
    with _lock:
        _store.clear()
