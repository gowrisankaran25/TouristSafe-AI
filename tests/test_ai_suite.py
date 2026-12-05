"""Tests for the 8-module AI Intelligence Suite and verified CSV retraining."""
from __future__ import annotations

import csv
import io
import os

import numpy as np
from PIL import Image

from app.ai_engine.predictor import FEATURES, generate_sample_data, train_model
from app.ai_engine.suite import (
    analyze_accident_image,
    classify_emergency_text,
    compute_tourist_safety_score,
    predict_crowd_density,
    predict_weather_risk,
    recommend_safe_route,
)
from app.extensions import db
from app.models import AIPrediction, RiskZone, SafeZone, TouristSafetyScore


def _login(client, username="testtourist"):
    return client.post("/login", data={"identity": username, "password": "Test@12345"})


def test_crowd_density_and_weather_models(app):
    with app.app_context():
        crowd = predict_crowd_density(26.9124, 75.7873, hour=17, zone_category="market", persist=False)
        assert 0 <= crowd["density_index"] <= 100
        assert crowd["density_level"] in ("Low", "Moderate", "High", "Overcrowded")
        assert 0 <= crowd["confidence"] <= 1

        weather = predict_weather_risk(26.9124, 75.7873, temp_c=43.0, rain_mm=15.0, wind_kmh=35.0, visibility_km=1.5, persist=False)
        assert weather["weather_risk_level"] in ("Low", "Moderate", "High", "Severe")
        assert weather["input_source"] == "manual_input"


def test_safe_route_avoids_risk_zone(app):
    with app.app_context():
        db.session.add(RiskZone(
            name="Central Hazard", risk_level="High", latitude=26.915, longitude=75.795,
            radius_m=800, is_restricted=True, source="test",
        ))
        db.session.add(SafeZone(
            name="Police Booth", category="police", latitude=26.908, longitude=75.792,
            radius_m=400, source="test",
        ))
        db.session.commit()
        route = recommend_safe_route(26.910, 75.785, 26.920, 75.805, persist=False)
        assert len(route["safest_route"]["waypoints"]) >= 2
        assert route["safest_route"]["distance_km"] > 0
        assert route["fastest_route"]["distance_km"] > 0
        assert route["safest_route"]["risk_score"] <= route["fastest_route"]["risk_score"] + 5


def test_emergency_text_classification(app):
    with app.app_context():
        med = classify_emergency_text("Severe bleeding and chest pain, need ambulance", persist=False)
        assert med["category"] == "medical"
        assert med["severity"] in ("High", "Critical")

        crime = classify_emergency_text("Someone stole my bag and wallet, need police", persist=False)
        assert crime["category"] == "crime"


def test_accident_image_detection_api(client, tourist, app):
    _login(client)
    img = Image.new("RGB", (128, 128), color=(220, 40, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    resp = client.post(
        "/api/ai/accident-detect",
        data={"image": (buf, "scene.png")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert "predicted_class" in data
    assert "confidence" in data
    assert "visual_features" in data


def test_safety_score_and_prediction_history(client, tourist, app):
    _login(client)
    resp = client.post("/api/ai/safety-score", json={"latitude": 26.9124, "longitude": 75.7873})
    assert resp.status_code == 200
    data = resp.get_json()
    assert 0 <= data["safety_score"] <= 100
    assert data["risk_level"] in ("Low", "Medium", "High")

    with app.app_context():
        assert TouristSafetyScore.query.count() == 1
        assert AIPrediction.query.filter_by(prediction_type="safety_score").count() == 1

    hist = client.get("/api/ai/predictions").get_json()
    assert hist["predictions"]
    assert hist["safety_scores"]


def test_retrain_on_verified_csv(tmp_path, app):
    csv_path = tmp_path / "verified.csv"
    x, y = generate_sample_data(120, seed=9)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FEATURES + ["risk_label"])
        for row, lbl in zip(x, y):
            w.writerow(list(np.round(row, 4)) + [["Low", "Medium", "High"][lbl]])

    model_file = tmp_path / "risk_test.joblib"
    with app.app_context():
        res = train_model(path=str(model_file), verified_csv=str(csv_path))
        assert res["data_origin"] == "validated_dataset"
        assert res["samples"] == 120
