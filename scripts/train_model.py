"""Train and persist all AI models (Crime Risk, Anomaly, Crowd, Weather, Vision, Triage)."""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.ai_engine.predictor import train_model  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train TouristSafe AI models")
    parser.add_argument("--csv", default=None, help="Path to a verified labelled CSV dataset")
    args = parser.parse_args()

    app = create_app(os.environ.get("FLASK_CONFIG", "development"))
    with app.app_context():
        result = train_model(verified_csv=args.csv)
        print("Training result:", result)
