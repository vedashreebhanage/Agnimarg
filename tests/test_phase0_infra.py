"""Phase 0 gate tests: settings, database and cache health, migrations (SQL generation only, no database needed)."""
import io
import os

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient

import cache
import db
import main
import ratelimit
import settings

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("DATABASE_URL", "REDIS_URL", "AGNIMARG_ENV"):
        monkeypatch.delenv(k, raising=False)
    db.dispose_all()
    ratelimit._hits.clear()
    yield
    db.dispose_all()


def _alembic_cfg():
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "migrations"))
    return cfg


# ---- settings
def test_settings_defaults():
    s = settings.load()
    assert s.env == "development" and s.database_url is None and s.redis_url is None and not s.is_production


def test_settings_read_environment(monkeypatch):
    monkeypatch.setenv("AGNIMARG_ENV", " Production ")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a:b@h/d")
    assert settings.load().is_production and settings.load().database_url.endswith("/d")


# ---- database health
def test_db_not_configured():
    assert db.check() == {"status": "not_configured"}


def test_db_ok_with_sqlite_memory(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    r = db.check()
    assert r["status"] == "ok" and r["dialect"] == "sqlite"


def test_db_down_never_leaks_password(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://agnimarg:TOPSECRET@127.0.0.1:1/agnimarg")
    r = db.check()
    assert r["status"] == "down" and "TOPSECRET" not in str(r)


# ---- cache health
def test_cache_not_configured():
    assert cache.check() == {"status": "not_configured"}


def test_cache_down(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    assert cache.check()["status"] == "down"


# ---- health endpoint
def test_health_reports_services_without_breaking():
    d = TestClient(main.app).get("/api/health").json()
    assert d["status"] == "ok" and d["database"]["status"] == "not_configured" and d["redis"]["status"] == "not_configured"


def test_health_stays_up_when_database_is_down(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://a:b@127.0.0.1:1/d")
    r = TestClient(main.app).get("/api/health")
    assert r.status_code == 200 and r.json()["database"]["status"] == "down"


# ---- migrations: SQL is generated, nothing is executed
def test_single_linear_migration_history():
    script = ScriptDirectory.from_config(_alembic_cfg())
    assert len(script.get_heads()) == 1                      # no branches
    revs = list(script.walk_revisions())                    # newest first
    assert revs[-1].down_revision is None                   # one root
    for newer, older in zip(revs, revs[1:]):
        assert newer.down_revision == older.revision        # a straight line


def test_upgrade_sql_enables_postgis_and_creates_meta_table(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/d")
    cfg = _alembic_cfg()
    cfg.output_buffer = io.StringIO()
    command.upgrade(cfg, "head", sql=True)
    sql = cfg.output_buffer.getvalue()
    assert "CREATE EXTENSION IF NOT EXISTS postgis" in sql and "CREATE TABLE app_meta" in sql


def test_downgrade_sql_drops_meta_table_but_not_postgis(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/d")
    cfg = _alembic_cfg()
    cfg.output_buffer = io.StringIO()
    command.downgrade(cfg, "0001:base", sql=True)
    sql = cfg.output_buffer.getvalue()
    assert "DROP TABLE IF EXISTS app_meta" in sql and "DROP EXTENSION" not in sql


# ---- files the deployment depends on
def test_deployment_files_exist_and_do_not_embed_real_secrets():
    for f in ("Dockerfile", "docker-compose.yml", ".dockerignore", ".env.example", "alembic.ini"):
        assert os.path.exists(os.path.join(ROOT, f)), f
    compose = open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8").read()
    assert "agnimarg-local-only" in compose and "AGNIMARG_SIGNING_KEY" not in compose
    assert ".env" in open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read().split()
