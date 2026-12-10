"""Runs only when AGNIMARG_TEST_DATABASE_URL points at an empty, disposable PostGIS database
(the CI service container, or the docker compose db). Applies the migration, checks it, rolls it back.
Never set this to a database that holds data you care about."""
import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

URL = os.environ.get("AGNIMARG_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="AGNIMARG_TEST_DATABASE_URL not set")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _cfg(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", URL)
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "migrations"))
    return cfg


def test_migration_up_down_up(monkeypatch):
    cfg = _cfg(monkeypatch)
    eng = create_engine(URL)
    command.upgrade(cfg, "head")
    with eng.connect() as c:
        assert c.execute(text("SELECT value FROM app_meta WHERE key='schema_phase'")).scalar() == "0"
        assert c.execute(text("SELECT PostGIS_Version()")).scalar()
    command.downgrade(cfg, "base")
    with eng.connect() as c:
        assert c.execute(text("SELECT to_regclass('app_meta')")).scalar() is None
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
