"""AI risk prediction engine.

A Random Forest classifier estimates relative tourist risk from contextual
features. An Isolation Forest flags unusual movement patterns. The model is
trained on a deterministic *sample* dataset so the app works offline; verified
datasets can be swapped in via ``scripts/generate_dataset.py`` / ``train_model``.

IMPORTANT: outputs are decision-support estimates, never a guarantee that an
area is safe or dangerous.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier

from ..extensions import db
from ..models import LocationHistory, RiskZone, SafeZone, SOSAlert, utcnow
from ..utils import haversine_km

FEATURES = [
    "hour", "is_night", "zone_risk", "nearby_risk_zones", "historical_incidents",
    "distance_to_safe_km", "crowd_density", "weather_condition", "weekend",
]

RISK_MAP = {0: "Low", 1: "Medium", 2: "High"}
LABEL_TO_ID = {"Low": 0, "Medium": 1, "High": 2}


def generate_sample_data(n_samples: int = 2400, seed: int = 42):
    """Create a reproducible synthetic training dataset (X, y)."""
    rng = np.random.default_rng(seed)
    rows = []
    labels = []
    for _ in range(n_samples):
        hour = int(rng.integers(0, 24))
        is_night = int(hour < 6 or hour >= 20)
        zone_risk = int(rng.choice([0, 1, 2, 3], p=[0.40, 0.30, 0.20, 0.10]))
        nearby_risk_zones = int(rng.integers(0, 5))
        historical_incidents = int(rng.poisson(1.2 + zone_risk * 0.6))
        distance_to_safe_km = float(np.clip(rng.exponential(1.8), 0.05, 12.0))
        crowd_density = int(rng.choice([0, 1, 2, 3], p=[0.25, 0.4, 0.25, 0.1]))
        weather_condition = int(rng.choice([0, 1, 2], p=[0.65, 0.25, 0.10]))
        weekend = int(rng.integers(0, 2))

        score = (
            0.9 * zone_risk
            + 0.55 * nearby_risk_zones
            + 0.35 * historical_incidents
            + 0.45 * distance_to_safe_km
            + 0.55 * is_night
            + 0.25 * (3 - crowd_density)
            + 0.4 * weather_condition
            + 0.1 * weekend
            + rng.normal(0, 0.55)
        )
        label = 0 if score < 4.0 else (1 if score < 7.5 else 2)
        rows.append([
            hour, is_night, zone_risk, nearby_risk_zones, historical_incidents,
            distance_to_safe_km, crowd_density, weather_condition, weekend,
        ])
        labels.append(label)
    return np.array(rows, dtype=float), np.array(labels, dtype=int)


def train_model(path: str | None = None, n_samples: int = 2400, verified_csv: str | None = None) -> dict:
    """Fit, evaluate and persist the model bundle (plus the 8-module AI suite)."""
    from .suite import _load_verified_crime_csv, train_suite_models

    data_origin = "demo_synthetic"
    source_desc = "Deterministic sample dataset — replace with verified incident data for production"
    if verified_csv and os.path.exists(verified_csv):
        x, y = _load_verified_crime_csv(verified_csv)
        data_origin = "validated_dataset"
        source_desc = f"Validated dataset ({os.path.basename(verified_csv)}, {len(x)} rows)"
    else:
        x, y = generate_sample_data(n_samples)

    clf = RandomForestClassifier(
        n_estimators=180, max_depth=9, min_samples_leaf=3,
        class_weight="balanced", random_state=42, n_jobs=-1,
    )
    clf.fit(x, y)

    # Isolation Forest learns normal contextual/movement patterns.
    normal_rows = x[y == 0]
    if len(normal_rows) < 20:
        normal_rows = x
    rng_speeds = np.clip(np.abs(np.random.default_rng(7).normal(1.5, 1.2, len(normal_rows))), 0, 8)
    movement_normal = np.column_stack([
        rng_speeds, normal_rows[:, 1], normal_rows[:, 6], normal_rows[:, 5],
    ])
    iso = IsolationForest(contamination=0.08, random_state=42, n_estimators=120)
    iso.fit(movement_normal)

    target = path or current_model_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    bundle = {
        "model": clf,
        "anomaly_model": iso,
        "features": FEATURES,
        "risk_map": RISK_MAP,
        "trained_at": utcnow().isoformat(),
        "samples": int(len(x)),
        "data_origin": data_origin,
        "source": source_desc,
    }
    joblib.dump(bundle, target)
    clear_model_cache()

    from sklearn.model_selection import cross_val_score

    try:
        accuracy = float(cross_val_score(clf, x, y, cv=3, scoring="accuracy").mean())
    except Exception:
        accuracy = float(clf.score(x, y))

    suite_info = {}
    try:
        suite_info = train_suite_models(verified_csv=verified_csv, n_samples=max(800, min(1600, len(x))))
    except Exception:
        suite_info = {}

    return {
        "path": target,
        "samples": int(len(x)),
        "accuracy": round(accuracy, 3),
        "data_origin": data_origin,
        "source": source_desc,
        "suite_metrics": suite_info.get("metrics", {}),
    }


def current_model_path() -> str:
    from flask import current_app

    try:
        return current_app.config.get("AI_MODEL_PATH") or os.path.join(
            os.path.dirname(__file__), "models", "risk_model.joblib"
        )
    except RuntimeError:
        return os.path.join(os.path.dirname(__file__), "models", "risk_model.joblib")


_bundle_cache: dict | None = None


def load_model() -> dict:
    """Load the persisted bundle, training it on first use if necessary."""
    global _bundle_cache
    if _bundle_cache is not None:
        return _bundle_cache
    path = current_model_path()
    if not os.path.exists(path):
        train_model(path)
    _bundle_cache = joblib.load(path)
    return _bundle_cache


def clear_model_cache() -> None:
    global _bundle_cache
    _bundle_cache = None


def _zone_risk_score(lat: float, lng: float) -> tuple[int, list[str], list[tuple[float, object]]]:
    zones = RiskZone.query.filter_by(is_active=True).all()
    nearby = [(haversine_km(lat, lng, z.latitude, z.longitude), z) for z in zones]
    nearby = [(d, z) for d, z in nearby if d <= max(3.0, z.radius_m / 1000.0)]
    if not nearby:
        return 0, [], []
    weights = {"Low": 1, "Medium": 2, "High": 3}
    closest = min(nearby, key=lambda item: item[0])
    intensity = weights.get(closest[1].risk_level, 1)
    if closest[0] < 0.6:
        score = intensity
    elif closest[0] < 1.5:
        score = max(0, intensity - 1)
    else:
        score = 0
    reasons = [f"Nearby risk zone: {closest[1].name} ({closest[1].risk_level} risk, {closest[0]:.1f} km away)"]
    return score, reasons, nearby


def _historical_incidents(lat: float, lng: float, days: int = 90) -> int:
    cutoff = utcnow() - timedelta(days=days)
    alerts = SOSAlert.query.filter(SOSAlert.reported_at >= cutoff).all()
    return sum(
        1 for a in alerts
        if haversine_km(lat, lng, a.latitude, a.longitude) <= 3.0
    )


def _distance_to_safe(lat: float, lng: float) -> float:
    zones = SafeZone.query.filter_by(is_active=True).all()
    if not zones:
        return 8.0
    return min(haversine_km(lat, lng, z.latitude, z.longitude) for z in zones)


def detect_unusual_activity(user_id: int | None, lat: float, lng: float) -> dict:
    """Flag movement that differs from the learned normal pattern."""
    bundle = load_model()
    iso = bundle["anomaly_model"]
    now = utcnow()
    speed = 0.0
    gap_hours = 0.0
    distance = 0.0
    accuracy = 20.0
    if user_id:
        last = (
            LocationHistory.query.filter_by(user_id=user_id)
            .order_by(LocationHistory.recorded_at.desc())
            .first()
        )
        if last:
            distance = haversine_km(last.latitude, last.longitude, lat, lng)
            gap_hours = max((now - last.recorded_at.replace(tzinfo=timezone.utc)).total_seconds() / 3600.0, 0.02)
            speed = distance / gap_hours
            accuracy = last.accuracy or 20.0
    hour = now.hour
    vector = np.array([[
        min(speed, 250.0), int(hour < 6 or hour >= 20),
        min(float(accuracy), 200.0), min(distance, 100.0),
    ]])
    score = float(iso.decision_function(vector)[0])
    unusual = bool(iso.predict(vector)[0] == -1)
    return {"unusual": unusual, "score": round(score, 3), "speed_kmh": round(speed, 1)}


def predict_risk(lat: float, lng: float, user_id: int | None = None) -> dict:
    """Return a risk assessment with score, category, reasons and advice.

    The returned ``disclaimer`` must always be displayed to the end user.
    """
    bundle = load_model()
    model = bundle["model"]
    now = utcnow()
    hour = now.hour
    is_night = int(hour < 6 or hour >= 20)
    zone_score, zone_reasons, nearby_zones = _zone_risk_score(lat, lng)
    incidents = _historical_incidents(lat, lng)
    safe_distance = _distance_to_safe(lat, lng)
    # Weather/crowd are not verified live inputs; conservative neutral defaults
    # are used until a trusted data provider is integrated.
    weather = 0
    crowd = 1
    weekend = int(now.weekday() >= 5)

    features = np.array([[
        hour, is_night, zone_score, len(nearby_zones), incidents,
        safe_distance, crowd, weather, weekend,
    ]])
    probabilities = model.predict_proba(features)[0]
    classes = list(model.classes_)
    confidence_by_label = {RISK_MAP.get(int(c), "Low"): float(p) for c, p in zip(classes, probabilities)}
    score = int(round(
        confidence_by_label.get("Low", 0) * 15
        + confidence_by_label.get("Medium", 0) * 55
        + confidence_by_label.get("High", 0) * 90
    ))
    category = "Low" if score < 35 else ("Medium" if score < 65 else "High")
    anomaly = detect_unusual_activity(user_id, lat, lng)

    reasons = []
    if is_night:
        reasons.append("It is currently night-time; visibility and help availability may be reduced.")
    if zone_reasons:
        reasons.extend(zone_reasons)
    if incidents:
        reasons.append(f"{incidents} emergency alert(s) recorded within 3 km in the last 90 days (sample/demo history).")
    if safe_distance > 2:
        reasons.append(f"Nearest mapped safe location is {safe_distance:.1f} km away.")
    if anomaly["unusual"]:
        reasons.append("Movement pattern differs from recent activity — verify that you are safe.")
    if not reasons:
        reasons.append("No elevated contextual signals detected in the available sample data.")

    recommendations = {
        "Low": [
            "Keep your phone charged and share your live location with a trusted contact.",
            "Save the national emergency number 112 in your phone.",
        ],
        "Medium": [
            "Stay in well-lit, populated areas and avoid isolated routes.",
            "Turn on live location sharing with a trusted contact.",
            "Review the nearest safe zones on the map before moving on.",
        ],
        "High": [
            "Consider moving to a nearby mapped safe zone or a crowded public place.",
            " Contact a trusted contact and keep your location sharing enabled.",
            "If you feel threatened, call 112 (India) immediately — the app does not dispatch services.",
        ],
    }[category]
    if anomaly["unusual"]:
        recommendations.insert(0, "Confirm your recent movement is intentional; stop sharing location if it is not you.")

    data_origin = bundle.get("data_origin", "demo_synthetic")
    importances = {}
    if hasattr(model, "feature_importances_"):
        importances = {
            fname: round(float(imp), 3)
            for fname, imp in sorted(
                zip(FEATURES, model.feature_importances_), key=lambda kv: kv[1], reverse=True
            )[:5]
        }

    result = {
        "latitude": round(lat, 6),
        "longitude": round(lng, 6),
        "risk_score": score,
        "risk_category": category,
        "confidence": round(max(confidence_by_label.values()), 3),
        "reasons": reasons,
        "recommendations": recommendations,
        "top_factors": importances,
        "nearby_risk_zones": [
            {"name": z.name, "level": z.risk_level, "distance_km": round(d, 2)} for d, z in nearby_zones[:5]
        ],
        "anomaly": anomaly,
        "data_origin": data_origin,
        "is_demo_prediction": data_origin != "validated_dataset",
        "model_source": bundle["source"],
        "trained_at": bundle["trained_at"],
        "disclaimer": (
            "This is an AI estimate based on limited sample data, not a guarantee of safety or danger. "
            "Always follow official advice and call 112 in immediate danger."
        ),
    }
    return result
