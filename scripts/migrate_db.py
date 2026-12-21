"""Idempotent database schema upgrade script (safe for SQLite & PostgreSQL).

Creates any missing tables (via SQLAlchemy metadata) and adds newly introduced
columns onto existing tables without dropping user data. Column definitions use
SQLAlchemy types so the generated DDL is portable across supported databases.
"""
from __future__ import annotations

import os
import sys

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, false, inspect, text

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402

# (table_name, column factory). Factories create a fresh Column for each call.
COLUMN_UPGRADES = [
    ("users", lambda: Column("fcm_token", String(255))),
    ("users", lambda: Column("api_token_hash", String(128))),
    ("users", lambda: Column("api_token_prefix", String(16))),
    ("sos_alerts", lambda: Column("emergency_category", String(32), nullable=False, server_default="general")),
    ("sos_alerts", lambda: Column("severity_level", String(16), nullable=False, server_default="High")),
    ("sos_alerts", lambda: Column("trigger_source", String(24), nullable=False, server_default="manual")),
    ("sos_alerts", lambda: Column("escalated", Boolean(), nullable=False, server_default=false())),
    ("sos_alerts", lambda: Column("escalated_at", DateTime(timezone=True))),
    ("sos_alerts", lambda: Column("escalation_level", Integer(), nullable=False, server_default=text("0"))),
    ("sos_alerts", lambda: Column("offline_queued_at", DateTime(timezone=True))),
    ("sos_alerts", lambda: Column("client_event_id", String(64))),
    ("risk_zones", lambda: Column("is_restricted", Boolean(), nullable=False, server_default=false())),
    ("rescue_teams", lambda: Column("current_latitude", Float())),
    ("rescue_teams", lambda: Column("current_longitude", Float())),
    ("rescue_teams", lambda: Column("last_location_at", DateTime(timezone=True))),
    ("notifications", lambda: Column("retry_count", Integer(), nullable=False, server_default=text("0"))),
    ("notifications", lambda: Column("max_retries", Integer(), nullable=False, server_default=text("3"))),
    ("notifications", lambda: Column("next_retry_at", DateTime(timezone=True))),
    ("notifications", lambda: Column("last_error", String(255), nullable=False, server_default="")),
    ("notifications", lambda: Column("is_read", Boolean(), nullable=False, server_default=false())),
]


def _add_column_ddl(table: str, column: Column, dialect) -> str:
    """Compile a portable ALTER TABLE ... ADD COLUMN statement."""
    parts = [f"ALTER TABLE {table} ADD COLUMN {column.name} {column.type.compile(dialect=dialect)}"]
    if not column.nullable:
        parts.append("NOT NULL")
    if column.server_default is not None:
        arg = column.server_default.arg
        if isinstance(arg, str):
            default_sql = "'" + arg.replace("'", "''") + "'"
        else:
            compiler = dialect.statement_compiler(dialect, None)
            default_sql = str(compiler.process(arg))
        parts.append(f"DEFAULT {default_sql}")
    return " ".join(parts)


def upgrade_schema() -> list[str]:
    """Create missing tables and add any missing columns. Returns applied column changes."""
    db.create_all()
    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    dialect = db.engine.dialect
    applied: list[str] = []

    for table, column_factory in COLUMN_UPGRADES:
        if table not in existing_tables:
            continue
        cols = {c["name"] for c in inspector.get_columns(table)}
        column = column_factory()
        if column.name in cols:
            continue
        db.session.execute(text(_add_column_ddl(table, column, dialect)))
        applied.append(f"{table}.{column.name}")

    # Ensure unique index for client_event_id if added via ALTER TABLE.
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
