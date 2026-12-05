"""Export the sample training dataset to CSV for inspection or replacement.

Replace rows with verified, anonymised incident data (no personal identifiers)
and retrain with ``python scripts/train_model.py`` after updating
``app/ai_engine/predictor.py`` to load your CSV.
"""
from __future__ import annotations

import csv
import os

from app.ai_engine.predictor import FEATURES, generate_sample_data

OUTPUT = os.path.join(os.path.dirname(__file__), "sample_incident_dataset.csv")

if __name__ == "__main__":
    x, y = generate_sample_data()
    with open(OUTPUT, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(FEATURES + ["risk_label"])
        for row, label in zip(x, y):
            writer.writerow([round(float(v), 4) for v in row] + ["Low", "Medium", "High"][label])
    print(f"Wrote {len(y)} sample rows to {OUTPUT}")
