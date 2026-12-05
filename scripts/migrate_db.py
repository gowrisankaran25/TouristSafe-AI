"""Idempotent database schema upgrade script (safe for existing SQLite & PostgreSQL DBs).

Creates any missing tables (via SQLAlchemy metadata) and adds newly introduced
columns onto existing tables without dropping user data.
"""
from __future__ import annotations

import os
import sys

from sqlalchemy import inspect, text

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402

# (table_name, column_name, sql_definition)
COLUMN_UPGRADES = [
    ("users", "fcm_token", "VARCHAR(255)"),
    ("users", "api_token_hash", "VARCHAR(128)"),
    ("users", "api_token_prefix", "VARCHAR(16)"),
    ("sos_alerts", "emergency_category", "VARCHAR(32) NOT NULL DEFAULT 'general'"),
    ("sos_alerts", "severity_level", "VARCHAR(16) NOT NULL DEFAULT 'High'"),
    ("sos_alerts", "trigger_source", "VARCHAR(24) NOT NULL DEFAULT 'manual'"),
    ("sos_alerts", "escalated", "BOOLEAN NOT NULL DEFAULT 0"),
    ("sos_alerts", "escalated_at", "DATETIME"),
    ("sos_alerts", "escalation_level", "INTEGER NOT NULL DEFAULT 0"),
    ("sos_alerts", "offline_queued_at", "DATETIME"),
    ("sos_alerts", "client_event_id", "VARCHAR(64)"),
    ("risk_zones", "is_restricted", "BOOLEAN NOT NULL DEFAULT 0"),
    ("rescue_teams", "current_latitude", "FLOAT"),
    ("rescue_teams", "current_longitude", "FLOAT"),
    ("rescue_teams", "last_location_at", "DATETIME"),
    ("notifications", "retry_count", "INTEGER NOT NULL DEFAULT 0"),
    ("notifications", "max_retries", "INTEGER NOT NULL DEFAULT 3"),
    ("notifications", "next_retry_at", "DATETIME"),
    ("notifications", "last_error", "VARCHAR(255) NOT NULL DEFAULT ''"),
    ("notifications", "is_read", "BOOLEAN NOT NULL DEFAULT 0"),
]


def upgrade_schema() -> list[str]:
    """Create missing tables and add any missing columns. Returns applied column changes."""
    db.create_all()
    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    applied: list[str] = []

    for table, column, ddl in COLUMN_UPGRADES:
        if table not in existing_tables:
            continue
        cols = {c["name"] for c in inspector.get_columns(table)}
        if column not in cols:
            db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
            applied.append(f"{table}.{column}")

    # Ensure unique index for client_event_id if added via ALTER TABLE
    if "sos_alerts.client_event_id" in applied:
        try:
            db.session.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_sos_alerts_client_event_id ON sos_alerts (client_event_id)")
            )
        except Exception:
            pass

    db.session.commit()
    return applied


if __name__ == "__main__":
    app = create_app(os.environ.get("FLASK_CONFIG", "development"))
    with app.app_context():
        changes = upgrade_schema()
        print("Database schema up to date. Added columns:", changes or "none")
