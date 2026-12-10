"""Phase 1 storage tests that run on SQLite: audit hash chain, report storage, database-backed simulations, SQL review."""
import io
import os
import sqlite3

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

import audit
import db
import models
import reports
import simulations
import store

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture()
def sqlite_url(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'app.db'}")
    db.dispose_all()
    store.reset_for_tests()
    yield
    db.dispose_all()
    store.reset_for_tests()


@pytest.fixture()
def audit_file(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(audit, "DB_PATH", str(tmp_path / "audit.db"))
    db.dispose_all()
    store.reset_for_tests()
    yield tmp_path / "audit.db"
    store.reset_for_tests()


# ---- audit hash chain
def test_chain_verifies_and_links_entries(audit_file):
    for i in range(4):
        audit.record("a", "x", {"i": i})
    assert audit.verify_chain() == {"ok": True, "entries": 4, "first_bad_seq": None}


def test_editing_an_entry_breaks_the_chain(audit_file):
    for i in range(4):
        audit.record("a", "x", {"i": i})
    con = sqlite3.connect(audit_file)
    con.execute("UPDATE audit_log SET actor='mallory' WHERE seq=2")
    con.commit()
    r = audit.verify_chain()
    assert r["ok"] is False and r["first_bad_seq"] == 2


def test_deleting_an_entry_breaks_the_chain(audit_file):
    for i in range(4):
        audit.record("a", "x", {"i": i})
    con = sqlite3.connect(audit_file)
    con.execute("DELETE FROM audit_log WHERE seq=2")
    con.commit()
    assert audit.verify_chain()["ok"] is False


def test_empty_log_is_valid(audit_file):
    assert audit.verify_chain()["ok"] is True


def test_old_sqlite_file_is_upgraded_in_place(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE audit_log (seq INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL)")
    con.execute("INSERT INTO audit_log (timestamp, actor, action, details) VALUES (1.0, 'old', 'x', '{\"k\": 1}')")
    con.commit(); con.close()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(audit, "DB_PATH", str(path))
    store.reset_for_tests()
    audit.record("new", "me", {})
    entries = audit.all_entries()
    assert [e["actor"] for e in entries] == ["old", "me"] and entries[0]["details"] == {"k": 1}
    assert audit.verify_chain()["ok"] is True          # the old, unchained row is skipped, not trusted
    store.reset_for_tests()


# ---- reports on SQL
def test_reports_roundtrip_on_database_url(sqlite_url, tmp_path):
    p = str(tmp_path / "ignored.db")
    rid = reports.add(p, reporter="r", role="official", fire_time="2026-04-15T14:30", lat=29.4, lon=79.4,
                      district="Nainital", size_class=reports.SIZES[0])
    assert reports.get(p, rid)["status"] == "new"
    assert reports.review(p, rid, "checked", "boss", "ok") is True
    assert reports.list_reports(p, district="Nainital")[0]["status"] == "checked"
    assert reports.review(p, 9999, "checked", "boss", "") is False
    assert not os.path.exists(p)                      # DATABASE_URL wins: no SQLite file is created


# ---- simulations stored in the database
def test_simulation_lifecycle_in_database(sqlite_url):
    sid = simulations.create({"payload": {"a": 1}, "signature": "s"}, {"safe_route": {"eta_min": 3.5}}, "alice")
    got = simulations.get(sid)
    assert got["created_by"] == "alice" and got["signed"]["signature"] == "s" and got["result"]["safe_route"]["eta_min"] == 3.5
    assert simulations.latest()["id"] == sid
    assert simulations.approve("nope", "b") == "unknown"
    assert simulations.approve(sid, "bob") == "ok"
    assert simulations.approve(sid, "carol") == "already_approved"
    assert simulations.get(sid)["approved_by"] == "bob"


def test_simulation_expiry_in_database(sqlite_url, monkeypatch):
    sid = simulations.create({}, {}, "alice")
    monkeypatch.setattr(simulations, "APPROVAL_WINDOW_SECONDS", -1)
    assert simulations.approve(sid, "bob") == "expired"


# ---- the SQL a reviewer will run
def test_core_schema_sql_has_every_spatial_table_and_index(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/d")
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "migrations"))
    cfg.output_buffer = io.StringIO()
    command.upgrade(cfg, "head", sql=True)
    sql = cfg.output_buffer.getvalue()
    for t in ("regions", "admin_units", "cells", "detections", "villages", "shelters", "risk_runs", "risk_cells",
              "audit_log", "field_reports", "simulations"):
        assert f"CREATE TABLE {t} " in sql, t
    assert sql.count("USING gist") == 7
    assert "geometry(MultiPolygon, 4326)" in sql


def test_models_match_migration_column_names():
    """Every column in backend/models.py appears in the migration SQL for the same table."""
    import re
    import glob
    src = "".join(open(f, encoding="utf-8").read() for f in sorted(glob.glob(os.path.join(ROOT, "migrations", "versions", "*.py"))))
    for table in models.metadata.sorted_tables:
        block = re.search(rf"CREATE TABLE {table.name} \((.*?)\)\"\"\"", src, re.S)
        assert block, table.name
        for col in table.columns:
            assert re.search(rf"\b{col.name}\b", block.group(1)), f"{table.name}.{col.name} missing from the migration"
