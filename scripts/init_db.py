"""Create database tables from the models. Safe to run repeatedly."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402

if __name__ == "__main__":
    app = create_app(os.environ.get("FLASK_CONFIG", "development"))
    with app.app_context():
        db.create_all()
        print("Tables created in:", app.config["SQLALCHEMY_DATABASE_URI"])
        print("Tables:", ", ".join(sorted(db.metadata.tables.keys())))
