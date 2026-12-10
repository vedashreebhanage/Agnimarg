"""Audit log: SQLite for the local demo, PostgreSQL when DATABASE_URL is set (see store.py).
Entries are hash-chained: each stores the hash of the previous one, so edits or deletions show up in verify_chain()."""
import hashlib
import json
import os
import threading
import time

from sqlalchemy import insert, select

import store
from models import audit_log

DB_PATH = os.environ.get(
    "AGNIMARG_AUDIT_DB_PATH", os.path.join(os.path.dirname(__file__), "data", "audit.db")
)
GENESIS = "0" * 64
_write_lock = threading.Lock()   # one writer at a time keeps the chain in order within this process


def _hash(prev_hash: str, ts: float, actor: str, action: str, details: dict) -> str:
    body = json.dumps({"prev": prev_hash, "ts": ts, "actor": actor, "action": action, "details": details},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def record(action: str, actor: str, details: dict | None = None) -> dict:
    ts = time.time()
    details = details or {}
    eng = store.engine_for(DB_PATH)
    with _write_lock, eng.begin() as conn:
        last = conn.execute(select(audit_log.c.entry_hash).order_by(audit_log.c.seq.desc()).limit(1)).scalar()
        prev = last or GENESIS
        h = _hash(prev, ts, actor, action, details)
        seq = conn.execute(insert(audit_log).values(timestamp=ts, actor=actor, action=action, details=details,
                                                    prev_hash=prev, entry_hash=h)).inserted_primary_key[0]
    return {"seq": int(seq), "timestamp": ts, "actor": actor, "action": action, "details": details}


def all_entries() -> list[dict]:
    with store.engine_for(DB_PATH).connect() as conn:
        rows = conn.execute(select(audit_log).order_by(audit_log.c.seq)).all()
    return [{"seq": r.seq, "timestamp": r.timestamp, "actor": r.actor, "action": r.action, "details": r.details}
            for r in rows]


def verify_chain() -> dict:
    """Recompute every hash. Returns {'ok': bool, 'entries': n, 'first_bad_seq': seq|None}."""
    with store.engine_for(DB_PATH).connect() as conn:
        rows = conn.execute(select(audit_log).order_by(audit_log.c.seq)).all()
    prev = GENESIS
    for r in rows:
        if r.entry_hash is None:          # written before hash chaining existed: skipped, not trusted
            prev = GENESIS
            continue
        if r.prev_hash != prev or _hash(prev, r.timestamp, r.actor, r.action, r.details) != r.entry_hash:
            return {"ok": False, "entries": len(rows), "first_bad_seq": int(r.seq)}
        prev = r.entry_hash
    return {"ok": True, "entries": len(rows), "first_bad_seq": None}
