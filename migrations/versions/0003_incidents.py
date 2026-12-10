"""Phase 2: incidents.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE incidents (
            id           text PRIMARY KEY,
            region       text NOT NULL,
            status       text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'verified', 'contained', 'closed', 'dismissed')),
            first_seen   double precision NOT NULL,
            last_seen    double precision NOT NULL,
            lat          double precision NOT NULL,
            lon          double precision NOT NULL,
            district     text,
            n_detections integer NOT NULL CHECK (n_detections > 0),
            max_frp      double precision,
            detections   jsonb NOT NULL,
            timeline     jsonb NOT NULL,
            updated_at   double precision NOT NULL
        )""")
    op.execute("CREATE INDEX incidents_region_status_idx ON incidents (region, status, last_seen DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS incidents CASCADE")
