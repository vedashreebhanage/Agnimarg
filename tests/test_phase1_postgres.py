"""Phase 1 gate on a real PostGIS database. Runs only when AGNIMARG_TEST_DATABASE_URL points at an empty,
disposable database (CI service container). It creates the schema, loads the synthetic sample, and checks:
row counts equal the source files, PostGIS answers equal the pure-Python answers, constraints reject bad data,
and concurrent approvals cannot both win."""
import json
import os
import random
import sys
import threading
import time

import pytest

URL = os.environ.get("AGNIMARG_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="AGNIMARG_TEST_DATABASE_URL not set")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import IntegrityError, DataError  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
SAMPLE = os.path.join(ROOT, "data", "sample", "uttarakhand")


@pytest.fixture(scope="module")
def pg():
    os.environ["DATABASE_URL"] = URL
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "migrations"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    import load_to_postgis as L
    eng = create_engine(URL)
    counts = L.load("uttarakhand", SAMPLE, eng)
    yield eng, counts
    import db
    db.dispose_all()
    command.downgrade(cfg, "base")
    os.environ.pop("DATABASE_URL", None)


def _file(name):
    return json.load(open(os.path.join(SAMPLE, name), encoding="utf-8"))


def test_row_counts_equal_source_files(pg):
    eng, counts = pg
    with eng.connect() as c:
        n = lambda t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar()  # noqa: E731
        assert n("admin_units") == len(_file("districts.geojson")["features"]) == counts["districts"]
        assert n("cells") == len(_file("cells.json")["cells"])
        assert n("detections") == len(_file("detections.json")["detections"])
        assert n("villages") == len(_file("villages.json")["villages"])
        assert n("risk_cells") == len(_file("risk.json")["cells"])


def test_loader_is_idempotent(pg):
    import load_to_postgis as L
    eng, _ = pg
    again = L.load("uttarakhand", SAMPLE, eng)
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM cells")).scalar() == again["cells"]
        assert c.execute(text("SELECT count(*) FROM regions")).scalar() == 1


def test_models_and_database_columns_agree(pg):
    import models
    eng, _ = pg
    with eng.connect() as c:
        for t in models.metadata.sorted_tables:
            cols = {r[0] for r in c.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": t.name})}
            assert {col.name for col in t.columns} <= cols, t.name


def test_postgis_district_matches_python(pg):
    import geo_db
    import web_api
    gj = _file("districts.geojson")
    rnd = random.Random(1)
    checked = 0
    for _ in range(300):
        lon, lat = rnd.uniform(77.0, 81.5), rnd.uniform(28.5, 31.8)
        expect = web_api.district_at(lon, lat, gj)
        assert geo_db.district_at("uttarakhand", lon, lat) == expect
        checked += expect is not None
    assert checked > 50                      # the sample rectangles cover a good share of the box


def test_bbox_query_matches_python_filter(pg):
    import geo_db
    cells = _file("cells.json")["cells"]
    w, s, e, n = 78.0, 29.0, 80.0, 31.0
    expect = {c[0] for c in cells if any(w <= c[2][i] <= e and s <= c[2][i + 1] <= n for i in range(0, 8, 2))}
    got = {r["cell_id"] for r in geo_db.cells_in_bbox("uttarakhand", w, s, e, n, limit=10000)}
    assert got == expect


def test_nearest_villages_sorted_by_distance(pg):
    import geo_db
    r = geo_db.nearest_villages("uttarakhand", 79.0, 30.0, k=5)
    assert len(r) == 5 and [x["km"] for x in r] == sorted(x["km"] for x in r)


def test_top_risk_cells_ranked_and_filtered(pg):
    import geo_db
    top = geo_db.top_risk_cells("uttarakhand", None, 10)
    assert [t["probability"] for t in top] == sorted((t["probability"] for t in top), reverse=True)
    d = top[0]["district"]
    assert all(t["district"] == d for t in geo_db.top_risk_cells("uttarakhand", d, 5))


def test_constraints_reject_bad_data(pg):
    eng, _ = pg
    with pytest.raises((IntegrityError, DataError)):
        with eng.begin() as c:
            c.execute(text("INSERT INTO regions (code, name) VALUES ('Bad Code', 'x')"))
    with pytest.raises((IntegrityError, DataError)):
        with eng.begin() as c:
            c.execute(text("UPDATE risk_cells SET probability = 1.5"))
    with pytest.raises((IntegrityError, DataError)):
        with eng.begin() as c:
            c.execute(text("INSERT INTO field_reports (created_at, reporter, role, fire_time, lat, lon, district, size_class) "
                           "VALUES (0, 'r', 'x', 't', 95, 0, 'd', 's')"))


def test_p95_point_query_is_fast(pg):
    import geo_db
    times = []
    for i in range(40):
        t0 = time.perf_counter()
        geo_db.district_at("uttarakhand", 79.0 + i * 0.01, 30.0)
        times.append(time.perf_counter() - t0)
    assert sorted(times)[int(0.95 * len(times))] < 0.2


def test_api_uses_postgis_and_database_storage(pg):
    import audit
    import main
    import ratelimit
    import reports
    import simulations
    from fastapi.testclient import TestClient
    ratelimit._hits.clear()
    os.environ["AGNIMARG_WEB_DIR"] = "/nonexistent"
    c = TestClient(main.app)
    try:
        r = c.get("/api/v1/regions/uttarakhand/locate?lat=30.0&lon=79.0")
        assert r.status_code in (200, 404) and (r.status_code == 404 or r.json()["engine"] == "postgis")
        assert c.get("/api/health").json()["database"]["status"] == "ok"
        audit.record("t", "tester", {"k": 1})
        assert audit.verify_chain()["ok"] is True
        rid = reports.add("ignored", reporter="r", role="official", fire_time="2026-04-15T10:00", lat=30.0, lon=79.0,
                          district="Chamoli", size_class="unknown")
        assert reports.get("ignored", rid)["reporter"] == "r"
    finally:
        os.environ.pop("AGNIMARG_WEB_DIR", None)


def test_audit_tampering_detected_in_postgres(pg):
    import audit
    eng, _ = pg
    for i in range(3):
        audit.record("a", "x", {"i": i})
    assert audit.verify_chain()["ok"]
    with eng.begin() as c:
        c.execute(text("UPDATE audit_log SET actor = 'mallory' WHERE seq = (SELECT max(seq) - 1 FROM audit_log)"))
    assert audit.verify_chain()["ok"] is False


def test_concurrent_approvals_only_one_wins(pg):
    import simulations
    sid = simulations.create({"payload": {}, "signature": "s"}, {"safe_route": {"eta_min": 1}}, "alice")
    results = []
    gate = threading.Barrier(6)

    def go(name):
        gate.wait()
        results.append(simulations.approve(sid, name))

    threads = [threading.Thread(target=go, args=(f"u{i}",)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1 and results.count("already_approved") == 5


def test_incidents_roundtrip_on_postgres(pg):
    import incident_store
    import incidents
    now = time.time()
    dets = [{"lat": 30.0, "lon": 79.0, "ts": now, "satellite": "N", "frp_mw": 3.0, "in_forest": True, "district": "Chamoli"}]
    res = incidents.ingest(dets, [], "uttarakhand", now)
    incident_store.save_many("ignored", res["changed"])
    got = incident_store.open_incidents("ignored", "uttarakhand")
    assert len(got) == 1 and got[0]["detections"][0]["lat"] == 30.0 and got[0]["timeline"][0]["event"] == "created"
    incidents.transition(got[0], "verified", "officer", "ok", now + 60)
    incident_store.save_many("ignored", [got[0]])
    assert incident_store.get("ignored", got[0]["id"])["status"] == "verified"
    with pytest.raises((IntegrityError, DataError)):
        with pg[0].begin() as c:
            c.execute(text("UPDATE incidents SET status = 'bogus'"))


def test_accounts_on_postgres(pg):
    import accounts
    import auth
    from sqlalchemy.exc import IntegrityError as IE
    r = accounts.register("pg_user", "pg_user@example.org", "correct-horse-battery")
    assert r["status"] in ("active", "pending")
    if r["status"] == "pending":
        assert accounts.confirm(r["confirm_token"])
    assert auth.verify_credentials("pg_user", "correct-horse-battery")["role"] == "citizen"
    with pytest.raises(accounts.AccountError):
        accounts.register("pg_user", "other@example.org", "correct-horse-battery")          # unique username
    with pytest.raises(accounts.AccountError):
        accounts.register("pg_user2", "pg_user@example.org", "correct-horse-battery")       # unique email
    with pytest.raises((IE, DataError)):
        with pg[0].begin() as c:
            c.execute(text("UPDATE users SET role = 'root'"))
    with pytest.raises((IE, DataError)):
        with pg[0].begin() as c:
            c.execute(text("UPDATE users SET status = 'banana'"))
    tok = auth.issue_token("pg_user", "citizen")
    payload = auth.verify_token(tok)
    assert payload is not None
    accounts.revoke_session(payload)
    assert auth.verify_token(tok) is None
