"""Accounts: users, emailed one-time tokens, revoked sessions.

Revision ID: 0006
Revises: 0005
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            username      text PRIMARY KEY CHECK (username ~ '^[a-z0-9_]{3,30}$'),
            email         text NOT NULL UNIQUE,
            password_hash text NOT NULL,
            role          text NOT NULL DEFAULT 'citizen' CHECK (role IN ('citizen', 'viewer', 'field_staff', 'official', 'authority')),
            status        text NOT NULL DEFAULT 'active' CHECK (status IN ('pending', 'active', 'disabled')),
            failed_logins integer NOT NULL DEFAULT 0,
            locked_until  double precision,
            prefs         jsonb NOT NULL,
            created_at    double precision NOT NULL,
            last_login    double precision
        )""")
    op.execute("""
        CREATE TABLE user_tokens (
            token_hash text PRIMARY KEY,
            username   text NOT NULL REFERENCES users (username) ON DELETE CASCADE,
            purpose    text NOT NULL CHECK (purpose IN ('confirm', 'reset')),
            expires_at double precision NOT NULL,
            used_at    double precision
        )""")
    op.execute("CREATE INDEX user_tokens_user_idx ON user_tokens (username, purpose)")
    op.execute("""
        CREATE TABLE revoked_sessions (
            sid        text PRIMARY KEY,
            expires_at double precision NOT NULL
        )""")


def downgrade() -> None:
    for t in ("revoked_sessions", "user_tokens", "users"):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
