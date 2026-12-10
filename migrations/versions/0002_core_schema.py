"""Phase 1: core schema. Application tables (match backend/models.py) and PostGIS spatial tables.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- application tables (same columns as backend/models.py; a CI test compares them)
    op.execute("""
        CREATE TABLE audit_log (
            seq        bigserial PRIMARY KEY,
            timestamp  double precision NOT NULL,
            actor      text NOT NULL,
            action     text NOT NULL,
            details    jsonb NOT NULL,
            prev_hash  text,
            entry_hash text
        )""")
    op.execute("""
        CREATE TABLE field_reports (
            id                bigserial PRIMARY KEY,
            created_at        double precision NOT NULL,
            reporter          text NOT NULL,
            role              text NOT NULL,
            fire_time         text NOT NULL,
            lat               double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
            lon               double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
            district          text NOT NULL,
            size_class        text NOT NULL,
            detection_ref     text,
            detection_verdict text,
            note              text NOT NULL DEFAULT '',
            photo_file        text,
            status            text NOT NULL DEFAULT 'new',
            reviewed_by       text,
            reviewed_at       double precision,
            review_note       text
        )""")
    op.execute("CREATE INDEX field_reports_district_idx ON field_reports (district)")
    op.execute("""
        CREATE TABLE simulations (
            id          text PRIMARY KEY,
            created_by  text NOT NULL,
            created_at  double precision NOT NULL,
            signed      jsonb NOT NULL,
            result      jsonb NOT NULL,
            approved_by text,
            approved_at double precision
        )""")

    # ---- region registry and administrative units (state -> district -> division -> range -> beat)
    op.execute("""
        CREATE TABLE regions (
            id      serial PRIMARY KEY,
            code    text NOT NULL UNIQUE CHECK (code ~ '^[a-z][a-z0-9_]*$'),
            name    text NOT NULL,
            country text NOT NULL DEFAULT 'IN',
            status  text NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'building', 'ready')),
            bbox    geometry(Polygon, 4326)
        )""")
    op.execute("""
        CREATE TABLE admin_units (
            id        serial PRIMARY KEY,
            region_id integer NOT NULL REFERENCES regions (id) ON DELETE CASCADE,
            parent_id integer REFERENCES admin_units (id) ON DELETE CASCADE,
            level     text NOT NULL CHECK (level IN ('district', 'division', 'range', 'beat')),
            name      text NOT NULL,
            division  text,
            geom      geometry(MultiPolygon, 4326) NOT NULL,
            UNIQUE (region_id, level, name)
        )""")
    op.execute("CREATE INDEX admin_units_geom_idx ON admin_units USING gist (geom)")

    # ---- 1 km grid cells that have burned (or are scored), detections, places
    op.execute("""
        CREATE TABLE cells (
            region_id    integer NOT NULL REFERENCES regions (id) ON DELETE CASCADE,
            cell_id      bigint NOT NULL,
            district_id  integer REFERENCES admin_units (id),
            geom         geometry(Polygon, 4326) NOT NULL,
            centre       geometry(Point, 4326) NOT NULL,
            fire_days    integer[] NOT NULL DEFAULT '{}',
            PRIMARY KEY (region_id, cell_id)
        )""")
    op.execute("CREATE INDEX cells_geom_idx ON cells USING gist (geom)")
    op.execute("CREATE INDEX cells_centre_idx ON cells USING gist (centre)")
    op.execute("""
        CREATE TABLE detections (
            id          bigserial PRIMARY KEY,
            region_id   integer NOT NULL REFERENCES regions (id) ON DELETE CASCADE,
            detected_on date NOT NULL,
            time_utc    text,
            satellite   text NOT NULL,
            confidence  text,
            frp_mw      real CHECK (frp_mw >= 0),
            in_forest   boolean NOT NULL DEFAULT false,
            source      text NOT NULL DEFAULT 'archive',
            geom        geometry(Point, 4326) NOT NULL
        )""")
    op.execute("CREATE INDEX detections_geom_idx ON detections USING gist (geom)")
    op.execute("CREATE INDEX detections_date_idx ON detections (region_id, detected_on)")
    op.execute("""
        CREATE TABLE villages (
            id        bigserial PRIMARY KEY,
            region_id integer NOT NULL REFERENCES regions (id) ON DELETE CASCADE,
            name      text NOT NULL,
            kind      text NOT NULL,
            population integer,
            geom      geometry(Point, 4326) NOT NULL
        )""")
    op.execute("CREATE INDEX villages_geom_idx ON villages USING gist (geom)")
    op.execute("""
        CREATE TABLE shelters (
            id        bigserial PRIMARY KEY,
            region_id integer NOT NULL REFERENCES regions (id) ON DELETE CASCADE,
            name      text NOT NULL,
            kind      text NOT NULL,
            verified  boolean NOT NULL DEFAULT false,
            source    text NOT NULL,
            capacity  integer CHECK (capacity IS NULL OR capacity >= 0),
            geom      geometry(Point, 4326) NOT NULL
        )""")
    op.execute("CREATE INDEX shelters_geom_idx ON shelters USING gist (geom)")

    # ---- risk runs (one per forecast date and model) and their per-cell probabilities
    op.execute("""
        CREATE TABLE risk_runs (
            id            serial PRIMARY KEY,
            region_id     integer NOT NULL REFERENCES regions (id) ON DELETE CASCADE,
            forecast_date date NOT NULL,
            model_version text NOT NULL,
            live          boolean NOT NULL DEFAULT false,
            source        text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            UNIQUE (region_id, forecast_date, model_version, live)
        )""")
    op.execute("""
        CREATE TABLE risk_cells (
            run_id      integer NOT NULL REFERENCES risk_runs (id) ON DELETE CASCADE,
            cell_id     bigint NOT NULL,
            district_id integer REFERENCES admin_units (id),
            probability real NOT NULL CHECK (probability >= 0 AND probability <= 1),
            centre      geometry(Point, 4326) NOT NULL,
            PRIMARY KEY (run_id, cell_id)
        )""")
    op.execute("CREATE INDEX risk_cells_centre_idx ON risk_cells USING gist (centre)")
    op.execute("CREATE INDEX risk_cells_rank_idx ON risk_cells (run_id, probability DESC)")


def downgrade() -> None:
    for t in ("risk_cells", "risk_runs", "shelters", "villages", "detections", "cells", "admin_units", "regions",
              "simulations", "field_reports", "audit_log"):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
