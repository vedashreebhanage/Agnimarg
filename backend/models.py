"""Table definitions shared by SQLite (no DATABASE_URL: local demo) and PostgreSQL (DATABASE_URL set).

The PostgreSQL copies of these tables are created by Alembic (migrations/versions/0002_core_schema.py); a CI test
checks the two stay in step. Spatial tables (districts, cells, ...) are PostGIS-only and live in the migration."""
from sqlalchemy import BigInteger, Column, Float, Integer, JSON, MetaData, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()
_JSON = JSON().with_variant(JSONB(), "postgresql")
_BIGPK = BigInteger().with_variant(Integer(), "sqlite")   # SQLite only auto-increments INTEGER primary keys

audit_log = Table(
    "audit_log", metadata,
    Column("seq", _BIGPK, primary_key=True, autoincrement=True),
    Column("timestamp", Float, nullable=False),
    Column("actor", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("details", _JSON, nullable=False),
    Column("prev_hash", Text),          # hash chain (Phase 6): hash of the previous entry
    Column("entry_hash", Text),         # hash of this entry
)

field_reports = Table(
    "field_reports", metadata,
    Column("id", _BIGPK, primary_key=True, autoincrement=True),
    Column("created_at", Float, nullable=False),
    Column("reporter", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("fire_time", Text, nullable=False),       # local time (IST), ISO format
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("district", Text, nullable=False),
    Column("size_class", Text, nullable=False),
    Column("detection_ref", Text),
    Column("detection_verdict", Text),
    Column("note", Text, nullable=False, server_default=""),
    Column("photo_file", Text),
    Column("status", Text, nullable=False, server_default="new"),
    Column("reviewed_by", Text),
    Column("reviewed_at", Float),
    Column("review_note", Text),
)

simulations = Table(
    "simulations", metadata,
    Column("id", Text, primary_key=True),
    Column("created_by", Text, nullable=False),
    Column("created_at", Float, nullable=False),
    Column("signed", _JSON, nullable=False),
    Column("result", _JSON, nullable=False),
    Column("approved_by", Text),
    Column("approved_at", Float),
)

incidents = Table(
    "incidents", metadata,
    Column("id", Text, primary_key=True),
    Column("region", Text, nullable=False),
    Column("status", Text, nullable=False, server_default="new"),   # new | verified | contained | closed | dismissed
    Column("first_seen", Float, nullable=False),
    Column("last_seen", Float, nullable=False),
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("district", Text),
    Column("n_detections", Integer, nullable=False),
    Column("max_frp", Float),
    Column("detections", _JSON, nullable=False),
    Column("timeline", _JSON, nullable=False),      # status changes and who made them
    Column("updated_at", Float, nullable=False),
)

subscriptions = Table(
    "subscriptions", metadata,
    Column("id", _BIGPK, primary_key=True, autoincrement=True),
    Column("channel", Text, nullable=False),          # email | webhook
    Column("target", Text, nullable=False),
    Column("region", Text, nullable=False),
    Column("district", Text),                         # null = whole region
    Column("confirmed", Integer, nullable=False, server_default="0"),
    Column("token", Text, nullable=False),            # confirm / unsubscribe secret
    Column("created_by", Text),                       # set for officials' webhook registrations
    Column("created_at", Float, nullable=False),
)

alerts = Table(
    "alerts", metadata,
    Column("id", Text, primary_key=True),
    Column("incident_id", Text, nullable=False),
    Column("region", Text, nullable=False),
    Column("district", Text),
    Column("headline", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("severity", Text, nullable=False),         # Minor | Moderate | Severe | Extreme (CAP values)
    Column("cap_xml", Text, nullable=False),
    Column("approved_by", Text, nullable=False),
    Column("created_at", Float, nullable=False),
    Column("delivery", _JSON, nullable=False),        # per-channel results
)

devices = Table(
    "devices", metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("region", Text, nullable=False),
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("key_hash", Text, nullable=False),          # sha256 of the device key; the key itself is shown once
    Column("active", Integer, nullable=False, server_default="1"),
    Column("created_by", Text, nullable=False),
    Column("created_at", Float, nullable=False),
)

sensor_readings = Table(
    "sensor_readings", metadata,
    Column("id", _BIGPK, primary_key=True, autoincrement=True),
    Column("device_id", Text, nullable=False),
    Column("ts", Float, nullable=False),
    Column("temp_c", Float),
    Column("humidity_pct", Float),
    Column("smoke_ppm", Float),
    Column("received_at", Float, nullable=False),
)

users = Table(
    "users", metadata,
    Column("username", Text, primary_key=True),
    Column("email", Text, nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("role", Text, nullable=False, server_default="citizen"),
    Column("status", Text, nullable=False, server_default="active"),     # pending (awaiting email) | active | disabled
    Column("failed_logins", Integer, nullable=False, server_default="0"),
    Column("locked_until", Float),
    Column("prefs", _JSON, nullable=False),                               # {"districts": [...], "language": "en"}
    Column("created_at", Float, nullable=False),
    Column("last_login", Float),
)

user_tokens = Table(
    "user_tokens", metadata,
    Column("token_hash", Text, primary_key=True),      # sha256 of the emailed token; the token itself is never stored
    Column("username", Text, nullable=False),
    Column("purpose", Text, nullable=False),           # confirm | reset
    Column("expires_at", Float, nullable=False),
    Column("used_at", Float),
)

revoked_sessions = Table(
    "revoked_sessions", metadata,
    Column("sid", Text, primary_key=True),
    Column("expires_at", Float, nullable=False),
)
