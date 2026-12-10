"""Phase 5: subscriptions and alerts.

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE subscriptions (
            id         bigserial PRIMARY KEY,
            channel    text NOT NULL CHECK (channel IN ('email', 'webhook')),
            target     text NOT NULL,
            region     text NOT NULL,
            district   text,
            confirmed  integer NOT NULL DEFAULT 0 CHECK (confirmed IN (0, 1)),
            token      text NOT NULL,
            created_by text,
            created_at double precision NOT NULL,
            UNIQUE (channel, target, region, district)
        )""")
    op.execute("""
        CREATE TABLE alerts (
            id          text PRIMARY KEY,
            incident_id text NOT NULL,
            region      text NOT NULL,
            district    text,
            headline    text NOT NULL,
            body        text NOT NULL,
            severity    text NOT NULL CHECK (severity IN ('Minor', 'Moderate', 'Severe', 'Extreme')),
            cap_xml     text NOT NULL,
            approved_by text NOT NULL,
            created_at  double precision NOT NULL,
            delivery    jsonb NOT NULL
        )""")
    op.execute("CREATE INDEX alerts_region_idx ON alerts (region, created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS alerts CASCADE")
    op.execute("DROP TABLE IF EXISTS subscriptions CASCADE")
