"""Development / production entry point for TouristSafe AI.

Usage (VS Code terminal on Windows):
    python run.py
"""
from __future__ import annotations

import os

from app import create_app, socketio

app = create_app(os.environ.get("FLASK_CONFIG", "development"))


@app.before_request
def ensure_database():
    """Create or safely upgrade tables automatically on first launch."""
    if not getattr(app, "_database_ready", False):
        from scripts.migrate_db import upgrade_schema

        upgrade_schema()
        app._database_ready = True


if __name__ == "__main__":
    print("\n  TouristSafe AI starting at http://127.0.0.1:5000")
    print("  Demo accounts (after `python scripts/seed_data.py`):")
    print("    tourist / Tourist@123    admin / Admin@123    rescue / Rescue@123\n")
    socketio.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=app.debug, allow_unsafe_werkzeug=True)
