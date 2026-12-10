"""Phase 0 baseline: PostGIS extension and a small metadata table.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("""
        CREATE TABLE app_meta (
            key        text PRIMARY KEY,
            value      text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("INSERT INTO app_meta (key, value) VALUES ('schema_phase', '0')")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app_meta")
    # The postgis extension is shared by later migrations and other databases' tooling: not dropped here.
