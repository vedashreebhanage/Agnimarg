"""Phase 7: field sensor devices and readings (hardware data contract).

Revision ID: 0005
Revises: 0004
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE devices (
            id         text PRIMARY KEY CHECK (id ~ '^[A-Za-z0-9_-]{3,40}$'),
            name       text NOT NULL,
            region     text NOT NULL,
            lat        double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
            lon        double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
            key_hash   text NOT NULL,
            active     integer NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_by text NOT NULL,
            created_at double precision NOT NULL
        )""")
    op.execute("""
        CREATE TABLE sensor_readings (
            id           bigserial PRIMARY KEY,
            device_id    text NOT NULL REFERENCES devices (id) ON DELETE CASCADE,
            ts           double precision NOT NULL,
            temp_c       double precision CHECK (temp_c BETWEEN -60 AND 150),
            humidity_pct double precision CHECK (humidity_pct BETWEEN 0 AND 100),
            smoke_ppm    double precision CHECK (smoke_ppm >= 0),
            received_at  double precision NOT NULL,
            UNIQUE (device_id, ts)
        )""")
    op.execute("CREATE INDEX sensor_readings_device_ts_idx ON sensor_readings (device_id, ts DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sensor_readings CASCADE")
    op.execute("DROP TABLE IF EXISTS devices CASCADE")
