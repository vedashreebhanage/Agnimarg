"""PostGIS spatial queries (Phase 1). Used only when DATABASE_URL points at PostgreSQL and the region has been
loaded (scripts/load_to_postgis.py). Everything here is a read-only SELECT with bound parameters."""
from sqlalchemy import text

import db


def available() -> bool:
    eng = db.engine()
    if eng is None or eng.dialect.name != "postgresql":
        return False
    try:
        with eng.connect() as c:
            return bool(c.execute(text("SELECT to_regclass('public.admin_units') IS NOT NULL")).scalar())
    except Exception:
        return False


def district_at(region: str, lon: float, lat: float) -> str | None:
    with db.engine().connect() as c:
        return c.execute(text("""
            SELECT a.name FROM admin_units a JOIN regions r ON r.id = a.region_id
            WHERE r.code = :code AND a.level = 'district'
              AND ST_Contains(a.geom, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326))
            ORDER BY a.name LIMIT 1"""), {"code": region, "lon": lon, "lat": lat}).scalar()


def cells_in_bbox(region: str, west: float, south: float, east: float, north: float, limit: int = 5000) -> list[dict]:
    with db.engine().connect() as c:
        rows = c.execute(text("""
            SELECT c.cell_id, ST_X(c.centre) AS lon, ST_Y(c.centre) AS lat, c.fire_days
            FROM cells c JOIN regions r ON r.id = c.region_id
            WHERE r.code = :code AND c.geom && ST_MakeEnvelope(:w, :s, :e, :n, 4326)
            ORDER BY c.cell_id LIMIT :lim"""),
            {"code": region, "w": west, "s": south, "e": east, "n": north, "lim": limit}).all()
    return [{"cell_id": r.cell_id, "lon": r.lon, "lat": r.lat, "fire_days": list(r.fire_days)} for r in rows]


def nearest_villages(region: str, lon: float, lat: float, k: int = 5) -> list[dict]:
    """k nearest villages with distance in km (geography cast gives true metres)."""
    with db.engine().connect() as c:
        rows = c.execute(text("""
            SELECT v.name, v.kind, ST_X(v.geom) AS lon, ST_Y(v.geom) AS lat,
                   ST_Distance(v.geom::geography, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) / 1000.0 AS km
            FROM villages v JOIN regions r ON r.id = v.region_id
            WHERE r.code = :code
            ORDER BY v.geom <-> ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) LIMIT :k"""),
            {"code": region, "lon": lon, "lat": lat, "k": k}).all()
    return [{"name": r.name, "kind": r.kind, "lon": r.lon, "lat": r.lat, "km": round(float(r.km), 3)} for r in rows]


def top_risk_cells(region: str, district: str | None, top: int = 20) -> list[dict]:
    """Highest-probability cells of the newest risk run (live runs preferred over backtests)."""
    with db.engine().connect() as c:
        rows = c.execute(text("""
            WITH run AS (
              SELECT rr.id FROM risk_runs rr JOIN regions r ON r.id = rr.region_id
              WHERE r.code = :code ORDER BY rr.live DESC, rr.forecast_date DESC, rr.id DESC LIMIT 1)
            SELECT k.cell_id, k.probability, ST_X(k.centre) AS lon, ST_Y(k.centre) AS lat, a.name AS district
            FROM risk_cells k JOIN run ON run.id = k.run_id LEFT JOIN admin_units a ON a.id = k.district_id
            WHERE (CAST(:district AS text) IS NULL OR a.name = CAST(:district AS text))
            ORDER BY k.probability DESC, k.cell_id LIMIT :top"""),
            {"code": region, "district": district, "top": top}).all()
    return [{"cell_id": r.cell_id, "probability": float(r.probability), "lon": r.lon, "lat": r.lat, "district": r.district}
            for r in rows]
