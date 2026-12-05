"""Comprehensive 8-module AI Intelligence Suite for TouristSafe AI.

Modules:
1. AI-Based Crime Risk Prediction (RandomForest + GradientBoosting)
2. Tourist Behaviour Anomaly Detection (IsolationForest + velocity/deviation checks)
3. Crowd Density Prediction (GradientBoostingRegressor)
4. AI-Based Safe Route Recommendation (A* risk-aware spatial pathfinding)
5. Weather-Based Tourist Risk Prediction (MLPClassifier + optional Open-Meteo fetch)
6. AI Image-Based Accident Detection (OpenCV feature extraction + MLPClassifier, optional TF hook)
7. Intelligent Emergency Classification (TF-IDF + LogisticRegression emergency triage)
8. Predictive Tourist Safety Score (Composite 0-100 safety score persisted to DB)

Every prediction explicitly records ``data_origin`` ('demo_synthetic' vs
'validated_dataset') and stores an audit trail in ``ai_predictions``.
"""
from __future__ import annotations

import csv
import heapq
import json
import math
import os
from datetime import datetime, timedelta, timezone

import joblib
import numpy as np
import requests
from flask import current_app
from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ..extensions import db
from ..models import (
    AIPrediction,
    EmergencyContact,
    RiskZone,
    SafeZone,
    TouristSafetyScore,
    User,
    utcnow,
)
from ..utils import haversine_km

SUITE_VERSION = "v2.0"

EMERGENCY_CLASSES = [
    "medical",
    "crime",
    "accident",
    "lost",
    "harassment",
    "natural_hazard",
    "general",
]

ACCIDENT_CLASSES = [
    "Normal / No Accident",
    "Traffic / Road Accident",
    "Fire / Smoke Hazard",
    "Medical / Fall Emergency",
]

WEATHER_CLASSES = ["Low", "Moderate", "High", "Severe"]

# Compact multilingual emergency training corpus for triage classification
_EMERGENCY_CORPUS: list[tuple[str, str]] = [
    ("chest pain bleeding unconscious ambulance doctor injury fainted heart attack", "medical"),
    ("broken leg severe fever allergic reaction breathing difficulty clinic hospital needed", "medical"),
    ("चोट लगी है खून बह रहा है बेहोश अस्पताल डॉक्टर", "medical"),
    ("stolen bag wallet pickpocket mugged robbed knife threat thief phone snatched", "crime"),
    ("break in hotel room scammer fraud assault threat police needed", "crime"),
    ("चोरी हो गई पर्स छीना गया पुलिस मदद", "crime"),
    ("car crash bike accident collision hit by vehicle overturned road crash", "accident"),
    ("slipped down stairs cliff fall injured on trail motorcycle crash", "accident"),
    ("सड़क दुर्घटना गाड़ी टकरा गई एक्सीडेंट", "accident"),
    ("lost my way cannot find hotel stranded alone dark street dead battery", "lost"),
    ("missed last bus no signal unfamiliar neighbourhood confused directions", "lost"),
    ("रास्ता भूल गया खो गया हूँ होटल नहीं मिल रहा", "lost"),
    ("someone is following me stalking catcalling unsafe driver harassing", "harassment"),
    ("driver took wrong route refusing to stop feeling threatened solo woman", "harassment"),
    ("पीछा कर रहा है परेशान कर रहा है असुरक्षित", "harassment"),
    ("flooding landslide heavy storm earthquake fire smoke trapped building", "natural_hazard"),
    ("flash flood heatstroke lightning cyclone power outage", "natural_hazard"),
    ("बाढ़ आ गई आग लगी है भूकंप", "natural_hazard"),
    ("need general safety information check in help desk guidance", "general"),
    ("please contact me need assistance unsure about local area", "general"),
]


def suite_model_path() -> str:
    try:
        return current_app.config.get("AI_SUITE_MODEL_PATH") or os.path.join(
            os.path.dirname(__file__), "models", "ai_suite.joblib"
        )
    except RuntimeError:
        return os.path.join(os.path.dirname(__file__), "models", "ai_suite.joblib")


def _generate_crowd_data(n: int = 1600, seed: int = 101):
    rng = np.random.default_rng(seed)
    # features: hour, day_of_week, is_weekend, zone_cat (0=general,1=market/tourist,2=station,3=park), weather_code(0..2), safe_nearby, risk_nearby
    X = np.column_stack([
        rng.integers(0, 24, n),
        rng.integers(0, 7, n),
        np.zeros(n),
        rng.choice([0, 1, 2, 3], n, p=[0.25, 0.35, 0.25, 0.15]),
        rng.choice([0, 1, 2], n, p=[0.65, 0.25, 0.10]),
        rng.integers(0, 6, n),
        rng.integers(0, 5, n),
    ]).astype(float)
    X[:, 2] = (X[:, 1] >= 5).astype(float)

    peak_day = np.exp(-0.5 * ((X[:, 0] - 16.5) / 4.0) ** 2) * 48.0
    cat_boost = np.where(X[:, 3] == 1, 24.0, np.where(X[:, 3] == 2, 20.0, np.where(X[:, 3] == 3, 12.0, 5.0)))
    y = (
        14.0
        + peak_day
        + cat_boost
        + X[:, 2] * 10.0
        - X[:, 4] * 9.0
        + X[:, 5] * 2.2
        + X[:, 6] * 3.0
        + rng.normal(0, 4.5, n)
    )
    y = np.clip(y, 3.0, 99.0)
    return X, y


def _generate_weather_data(n: int = 1600, seed: int = 202):
    rng = np.random.default_rng(seed)
    temp = rng.uniform(5.0, 47.0, n)
    rain = rng.exponential(4.0, n)
    wind = rng.exponential(14.0, n)
    humidity = rng.uniform(20.0, 98.0, n)
    visibility = np.clip(10.0 - rain * 0.35 - rng.exponential(0.6, n), 0.2, 10.0)
    hour = rng.integers(0, 24, n)
    X = np.column_stack([temp, rain, wind, humidity, visibility, hour]).astype(float)

    severity = (
        (np.maximum(0, temp - 37.0) * 0.45)
        + (np.maximum(0, 10.0 - temp) * 0.30)
        + (rain * 0.28)
        + (np.maximum(0, wind - 22.0) * 0.18)
        + (np.maximum(0, 4.0 - visibility) * 0.9)
        + ((hour < 6) | (hour >= 20)) * 0.6
        + rng.normal(0, 0.4, n)
    )
    y = np.where(severity < 2.2, 0, np.where(severity < 4.8, 1, np.where(severity < 7.8, 2, 3)))
    return X, y


def _generate_accident_vision_data(n: int = 1200, seed: int = 303):
    """Synthetic 12-D OpenCV visual feature vectors for 4 incident classes."""
    rng = np.random.default_rng(seed)
    per_class = n // 4
    feats, labels = [], []
    # Feature order:
    # [edge_density, sobel_mean, laplacian_var, red_ratio, orange_ratio, dark_ratio,
    #  bright_ratio, entropy, sat_mean, high_contrast, aspect_clutter, texture_std]
    means = [
        [0.06, 18, 120, 0.03, 0.03, 0.12, 0.15, 4.8, 0.28, 0.10, 0.18, 28],  # 0: Normal
        [0.24, 52, 680, 0.11, 0.06, 0.24, 0.22, 6.4, 0.42, 0.38, 0.55, 58],  # 1: Traffic Accident
        [0.18, 40, 420, 0.22, 0.28, 0.38, 0.32, 6.2, 0.68, 0.45, 0.42, 50],  # 2: Fire / Smoke
        [0.15, 34, 350, 0.26, 0.07, 0.20, 0.16, 5.7, 0.46, 0.30, 0.48, 44],  # 3: Medical / Fall
    ]
    stds = [
        [0.03, 7, 60, 0.02, 0.02, 0.06, 0.07, 0.6, 0.09, 0.05, 0.08, 9],
        [0.06, 12, 180, 0.05, 0.03, 0.08, 0.09, 0.5, 0.11, 0.10, 0.12, 12],
        [0.05, 11, 140, 0.07, 0.08, 0.10, 0.10, 0.6, 0.12, 0.11, 0.10, 12],
        [0.05, 10, 120, 0.08, 0.03, 0.07, 0.08, 0.6, 0.11, 0.09, 0.11, 10],
    ]
    for cls_idx in range(4):
        block = rng.normal(means[cls_idx], stds[cls_idx], size=(per_class, 12))
        block = np.clip(block, 0.0, None)
        feats.append(block)
        labels.append(np.full(per_class, cls_idx, dtype=int))
    return np.vstack(feats), np.concatenate(labels)


def _load_verified_crime_csv(csv_path: str):
    """Load validated CSV dataset with the 9 crime-risk features + label column."""
    from .predictor import FEATURES, LABEL_TO_ID

    rows, labels = [], []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                vec = [float(row[col]) for col in FEATURES]
                raw_lbl = str(row.get("risk_label", row.get("label", ""))).strip()
                if raw_lbl in LABEL_TO_ID:
                    lbl = LABEL_TO_ID[raw_lbl]
                else:
                    lbl = int(raw_lbl)
                if lbl not in (0, 1, 2):
                    continue
                rows.append(vec)
                labels.append(lbl)
            except (KeyError, ValueError, TypeError):
                continue
    if len(rows) < 30:
        raise ValueError("Verified dataset must contain at least 30 valid labelled rows.")
    return np.array(rows, dtype=float), np.array(labels, dtype=int)


def train_suite_models(
    path: str | None = None,
    verified_csv: str | None = None,
    n_samples: int = 1600,
) -> dict:
    """Train & evaluate all models in the 8-module AI suite and persist bundle."""
    from .predictor import FEATURES, generate_sample_data

    data_origin = "demo_synthetic"
    source_desc = "Deterministic synthetic training dataset — replace with verified CSV for production"
    if verified_csv and os.path.exists(verified_csv):
        x_crime, y_crime = _load_verified_crime_csv(verified_csv)
        data_origin = "validated_dataset"
        source_desc = f"Validated dataset ({os.path.basename(verified_csv)}, {len(x_crime)} rows)"
    else:
        x_crime, y_crime = generate_sample_data(n_samples=max(n_samples, 1200))

    xc_tr, xc_te, yc_tr, yc_te = train_test_split(x_crime, y_crime, test_size=0.2, random_state=42, stratify=y_crime)
    crime_gb = GradientBoostingClassifier(n_estimators=120, max_depth=4, random_state=42)
    crime_gb.fit(xc_tr, yc_tr)
    crime_acc = float(accuracy_score(yc_te, crime_gb.predict(xc_te)))
    crime_f1 = float(f1_score(yc_te, crime_gb.predict(xc_te), average="weighted"))

    # Crowd Density Regressor
    x_crowd, y_crowd = _generate_crowd_data(n_samples)
    xcr_tr, xcr_te, ycr_tr, ycr_te = train_test_split(x_crowd, y_crowd, test_size=0.2, random_state=42)
    crowd_reg = GradientBoostingRegressor(n_estimators=120, max_depth=4, random_state=42)
    crowd_reg.fit(xcr_tr, ycr_tr)
    crowd_pred = crowd_reg.predict(xcr_te)
    crowd_mae = float(mean_absolute_error(ycr_te, crowd_pred))
    crowd_r2 = float(r2_score(ycr_te, crowd_pred))

    # Weather Risk Neural Net (MLPClassifier)
    x_w, y_w = _generate_weather_data(n_samples)
    xw_tr, xw_te, yw_tr, yw_te = train_test_split(x_w, y_w, test_size=0.2, random_state=42, stratify=y_w)
    weather_clf = Pipeline([
        ("scaler", StandardScaler()),
        ("mlp", MLPClassifier(hidden_layer_sizes=(48, 24), max_iter=600, early_stopping=True, random_state=42)),
    ])
    weather_clf.fit(xw_tr, yw_tr)
    weather_acc = float(accuracy_score(yw_te, weather_clf.predict(xw_te)))

    # Accident Vision Neural Net (MLPClassifier on 12-D OpenCV features)
    x_vis, y_vis = _generate_accident_vision_data(min(1200, max(600, n_samples)))
    xv_tr, xv_te, yv_tr, yv_te = train_test_split(x_vis, y_vis, test_size=0.2, random_state=42, stratify=y_vis)
    vision_clf = Pipeline([
        ("scaler", StandardScaler()),
        ("mlp", MLPClassifier(hidden_layer_sizes=(48, 24), max_iter=600, early_stopping=True, random_state=42)),
    ])
    vision_clf.fit(xv_tr, yv_tr)
    vision_acc = float(accuracy_score(yv_te, vision_clf.predict(xv_te)))

    # Emergency Text Triage Classifier
    texts = [t for t, _ in _EMERGENCY_CORPUS] * 3
    labels = [l for _, l in _EMERGENCY_CORPUS] * 3
    triage_clf = Pipeline([
        ("tfidf", TfidfVectorizer(lowercase=True, ngram_range=(1, 2), sublinear_tf=True)),
        ("clf", LogisticRegression(max_iter=400, class_weight="balanced", random_state=42)),
    ])
    triage_clf.fit(texts, labels)
    triage_acc = float(accuracy_score(labels, triage_clf.predict(texts)))

    metrics = {
        "crime_gb_accuracy": round(crime_acc, 4),
        "crime_gb_f1": round(crime_f1, 4),
        "crowd_mae": round(crowd_mae, 2),
        "crowd_r2": round(crowd_r2, 4),
        "weather_mlp_accuracy": round(weather_acc, 4),
        "vision_mlp_accuracy": round(vision_acc, 4),
        "triage_accuracy": round(triage_acc, 4),
    }

    target = path or suite_model_path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    bundle = {
        "version": SUITE_VERSION,
        "trained_at": utcnow().isoformat(),
        "data_origin": data_origin,
        "source": source_desc,
        "crime_features": FEATURES,
        "crime_gb": crime_gb,
        "crowd_reg": crowd_reg,
        "weather_clf": weather_clf,
        "vision_clf": vision_clf,
        "triage_clf": triage_clf,
        "metrics": metrics,
        "tensorflow_available": _tensorflow_available(),
    }
    joblib.dump(bundle, target)
    clear_suite_cache()
    return {"path": target, "data_origin": data_origin, "source": source_desc, "metrics": metrics}


_suite_cache: dict | None = None


def clear_suite_cache() -> None:
    global _suite_cache
    _suite_cache = None


def load_suite_models() -> dict:
    global _suite_cache
    if _suite_cache is not None:
        return _suite_cache
    path = suite_model_path()
    if not os.path.exists(path):
        train_suite_models(path=path)
    _suite_cache = joblib.load(path)
    return _suite_cache


def _tensorflow_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("tensorflow") is not None
    except Exception:
        return False


def _persist_prediction(
    prediction_type: str,
    label: str,
    confidence: float,
    explanation: str,
    input_summary: dict,
    output_payload: dict,
    user_id: int | None = None,
    lat: float | None = None,
    lng: float | None = None,
    data_origin: str = "demo_synthetic",
):
    """Best-effort persistence to ``ai_predictions`` table without disrupting inference."""
    try:
        entry = AIPrediction(
            user_id=user_id,
            prediction_type=prediction_type,
            latitude=lat,
            longitude=lng,
            input_summary_json=json.dumps(input_summary, default=str)[:4000],
            output_json=json.dumps(output_payload, default=str)[:8000],
            predicted_label=str(label)[:64],
            confidence=round(float(confidence), 4),
            explanation=str(explanation)[:2000],
            data_origin=data_origin,
            model_version=SUITE_VERSION,
        )
        db.session.add(entry)
        db.session.commit()
    except Exception:
        db.session.rollback()


# ----------------------- Module 3: Crowd Density -----------------------------

def predict_crowd_density(
    lat: float,
    lng: float,
    hour: int | None = None,
    zone_category: str = "tourist",
    weather_code: int = 0,
    user_id: int | None = None,
    persist: bool = True,
) -> dict:
    bundle = load_suite_models()
    now = utcnow()
    hr = int(hour if hour is not None else now.hour) % 24
    dow = now.weekday()
    is_weekend = int(dow >= 5)
    cat_map = {"general": 0, "tourist": 1, "market": 1, "station": 2, "transport": 2, "park": 3, "safe_area": 3}
    cat_id = cat_map.get((zone_category or "tourist").lower(), 1)

    safe_zones = SafeZone.query.filter_by(is_active=True).all()
    risk_zones = RiskZone.query.filter_by(is_active=True).all()
    safe_nearby = sum(1 for z in safe_zones if haversine_km(lat, lng, z.latitude, z.longitude) <= 3.0)
    risk_nearby = sum(1 for z in risk_zones if haversine_km(lat, lng, z.latitude, z.longitude) <= 3.0)

    vec = np.array([[hr, dow, is_weekend, cat_id, weather_code, min(safe_nearby, 5), min(risk_nearby, 4)]], dtype=float)
    density = float(np.clip(bundle["crowd_reg"].predict(vec)[0], 0.0, 100.0))
    if density < 25:
        level = "Low"
        advice = "Low foot traffic; avoid isolated alleys and share live location when walking alone."
    elif density < 55:
        level = "Moderate"
        advice = "Balanced crowd density with normal situational awareness."
    elif density < 80:
        level = "High"
        advice = "Busy tourist area; secure valuables against pickpockets and confirm meeting points."
    else:
        level = "Overcrowded"
        advice = "Dense crowd risk; watch exits, avoid bottlenecks, and keep emergency contacts ready."

    confidence = round(float(max(0.62, min(0.94, 0.86 - abs(density - 50) * 0.002))), 3)
    explanation = (
        f"Estimated density index {density:.0f}/100 ({level}) for {hr:02d}:00 UTC "
        f"({'weekend' if is_weekend else 'weekday'}, category={zone_category}, "
        f"{safe_nearby} mapped safe zone(s), {risk_nearby} risk zone(s) within 3 km)."
    )
    result = {
        "latitude": round(lat, 6),
        "longitude": round(lng, 6),
        "density_index": round(density, 1),
        "density_level": level,
        "confidence": confidence,
        "advice": advice,
        "explanation": explanation,
        "data_origin": bundle["data_origin"],
        "model_metrics": {"mae": bundle["metrics"]["crowd_mae"], "r2": bundle["metrics"]["crowd_r2"]},
        "disclaimer": "Crowd estimate derived from contextual time/zone features, not live CCTV/telco feeds.",
    }
    if persist:
        _persist_prediction(
            "crowd_density", level, confidence, explanation,
            {"lat": lat, "lng": lng, "hour": hr, "zone_category": zone_category},
            result, user_id=user_id, lat=lat, lng=lng, data_origin=bundle["data_origin"],
        )
    return result


# ----------------------- Module 4: Safe Route Recommendation -----------------

def recommend_safe_route(
    start_lat: float,
    start_lng: float,
    end_lat: float,
    end_lng: float,
    user_id: int | None = None,
    persist: bool = True,
) -> dict:
    """Compute Fastest vs AI-Safest route between two coordinates using A* over a local grid."""
    direct_km = haversine_km(start_lat, start_lng, end_lat, end_lng)
    is_night = utcnow().hour < 6 or utcnow().hour >= 20
    risk_zones = RiskZone.query.filter_by(is_active=True).all()
    safe_zones = SafeZone.query.filter_by(is_active=True).all()

    grid_n = 15
    pad = max(0.008, min(0.05, direct_km * 0.006))
    min_lat = min(start_lat, end_lat) - pad
    max_lat = max(start_lat, end_lat) + pad
    min_lng = min(start_lng, end_lng) - pad
    max_lng = max(start_lng, end_lng) + pad

    def node_coord(r: int, c: int) -> tuple[float, float]:
        lat = min_lat + (max_lat - min_lat) * (r / (grid_n - 1))
        lng = min_lng + (max_lng - min_lng) * (c / (grid_n - 1))
        return lat, lng

    def point_risk_penalty(lat: float, lng: float) -> float:
        penalty = 0.0
        for rz in risk_zones:
            d_m = haversine_km(lat, lng, rz.latitude, rz.longitude) * 1000.0
            radius = max(rz.radius_m, 250)
            if d_m <= radius * 1.35:
                weight = {"Low": 0.4, "Medium": 1.6, "High": 4.2}.get(rz.risk_level, 1.5)
                if getattr(rz, "is_restricted", False):
                    weight *= 2.5
                if is_night:
                    weight *= 1.35
                proximity = max(0.15, 1.0 - (d_m / (radius * 1.45)))
                penalty += weight * proximity
        for sz in safe_zones:
            d_m = haversine_km(lat, lng, sz.latitude, sz.longitude) * 1000.0
            if d_m <= max(sz.radius_m, 350):
                penalty = max(0.0, penalty - 0.18)
        return penalty

    # Find closest grid nodes for start and end
    def nearest_node(target_lat: float, target_lng: float) -> tuple[int, int]:
        best = (0, 0)
        best_d = 1e9
        for r in range(grid_n):
            for c in range(grid_n):
                la, ln = node_coord(r, c)
                d = haversine_km(la, ln, target_lat, target_lng)
                if d < best_d:
                    best_d = d
                    best = (r, c)
        return best

    start_node = nearest_node(start_lat, start_lng)
    end_node = nearest_node(end_lat, end_lng)

    def astar(risk_weight: float) -> tuple[list[tuple[float, float]], float, float]:
        pq = [(0.0, start_node)]
        came_from: dict[tuple[int, int], tuple[int, int] | None] = {start_node: None}
        g_cost = {start_node: 0.0}
        neighbors = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]
        while pq:
            _, cur = heapq.heappop(pq)
            if cur == end_node:
                break
            c_lat, c_lng = node_coord(*cur)
            for dr, dc in neighbors:
                nr, nc = cur[0] + dr, cur[1] + dc
                if not (0 <= nr < grid_n and 0 <= nc < grid_n):
                    continue
                n_lat, n_lng = node_coord(nr, nc)
                step_km = haversine_km(c_lat, c_lng, n_lat, n_lng)
                r_pen = point_risk_penalty(n_lat, n_lng) * risk_weight * max(step_km, 0.15)
                new_cost = g_cost[cur] + step_km + r_pen
                nxt = (nr, nc)
                if new_cost < g_cost.get(nxt, 1e12):
                    g_cost[nxt] = new_cost
                    came_from[nxt] = cur
                    h = haversine_km(n_lat, n_lng, end_lat, end_lng)
                    heapq.heappush(pq, (new_cost + h, nxt))

        path_nodes = []
        cur = end_node
        while cur is not None:
            path_nodes.append(node_coord(*cur))
            cur = came_from.get(cur)
        path_nodes.reverse()
        # Snap exact endpoints
        if path_nodes:
            path_nodes[0] = (round(start_lat, 6), round(start_lng, 6))
            path_nodes[-1] = (round(end_lat, 6), round(end_lng, 6))
        else:
            path_nodes = [(round(start_lat, 6), round(start_lng, 6)), (round(end_lat, 6), round(end_lng, 6))]

        total_dist = sum(
            haversine_km(path_nodes[i][0], path_nodes[i][1], path_nodes[i + 1][0], path_nodes[i + 1][1])
            for i in range(len(path_nodes) - 1)
        )
        avg_pen = sum(point_risk_penalty(p[0], p[1]) for p in path_nodes) / max(1, len(path_nodes))
        risk_score = min(98.0, round(avg_pen * 18.0 + (15.0 if is_night else 5.0), 1))
        return [(round(p[0], 6), round(p[1], 6)) for p in path_nodes], round(total_dist, 2), risk_score

    fast_pts, fast_km, fast_risk = astar(risk_weight=0.05)
    safe_pts, safe_km, safe_risk = astar(risk_weight=2.4)

    avoided = []
    for rz in risk_zones:
        on_fast = any(haversine_km(p[0], p[1], rz.latitude, rz.longitude) * 1000.0 <= max(rz.radius_m, 400) for p in fast_pts)
        on_safe = any(haversine_km(p[0], p[1], rz.latitude, rz.longitude) * 1000.0 <= max(rz.radius_m, 400) for p in safe_pts)
        if on_fast and not on_safe:
            avoided.append(rz.name)

    checkpoints = []
    for sz in safe_zones:
        min_d = min(haversine_km(p[0], p[1], sz.latitude, sz.longitude) for p in safe_pts)
        if min_d <= 1.2:
            checkpoints.append({"name": sz.name, "category": sz.category, "distance_km": round(min_d, 2)})

    reduction = round(max(0.0, ((fast_risk - safe_risk) / max(fast_risk, 1.0)) * 100.0), 1)
    confidence = 0.84 if risk_zones else 0.68
    explanation = (
        f"Safest route covers {safe_km:.2f} km (~{max(1, round(safe_km * 12))} min walk) with estimated route risk "
        f"{safe_risk}/100 vs {fast_risk}/100 on the direct path"
        + (f", detouring around {', '.join(avoided[:3])}." if avoided else ".")
    )
    result = {
        "safest_route": {
            "waypoints": safe_pts,
            "distance_km": safe_km,
            "eta_walk_min": max(1, round(safe_km * 12)),
            "risk_score": safe_risk,
        },
        "fastest_route": {
            "waypoints": fast_pts,
            "distance_km": fast_km,
            "eta_walk_min": max(1, round(fast_km * 12)),
            "risk_score": fast_risk,
        },
        "risk_reduction_pct": reduction,
        "avoided_risk_zones": avoided,
        "safe_checkpoints": checkpoints[:5],
        "night_mode": is_night,
        "confidence": confidence,
        "explanation": explanation,
        "data_origin": "demo_synthetic",
        "disclaimer": "Waypoint guidance uses mapped sample zones; verify street access and lighting locally.",
    }
    if persist:
        _persist_prediction(
            "safe_route", f"Risk {safe_risk}/100", confidence, explanation,
            {"start": [start_lat, start_lng], "end": [end_lat, end_lng]},
            {"safe_km": safe_km, "fast_km": fast_km, "risk_reduction_pct": reduction},
            user_id=user_id, lat=start_lat, lng=start_lng, data_origin="demo_synthetic",
        )
    return result


# ----------------------- Module 5: Weather-Based Risk ------------------------

def _fetch_open_meteo(lat: float, lng: float) -> dict | None:
    if not current_app.config.get("LIVE_WEATHER_ENABLED", False):
        return None
    try:
        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lng,
                "current": "temperature_2m,relative_humidity_2m,rain,wind_speed_10m,visibility",
                "timezone": "UTC",
            },
            timeout=4,
        )
        if resp.status_code == 200:
            cur = (resp.json() or {}).get("current") or {}
            return {
                "temp_c": float(cur.get("temperature_2m", 28.0)),
                "humidity_pct": float(cur.get("relative_humidity_2m", 55.0)),
                "rain_mm": float(cur.get("rain", 0.0)),
                "wind_kmh": float(cur.get("wind_speed_10m", 10.0)),
                "visibility_km": float(cur.get("visibility", 10000.0)) / 1000.0,
                "weather_source": "open_meteo_live",
            }
    except Exception:
        return None
    return None


def predict_weather_risk(
    lat: float,
    lng: float,
    temp_c: float | None = None,
    rain_mm: float | None = None,
    wind_kmh: float | None = None,
    humidity_pct: float | None = None,
    visibility_km: float | None = None,
    user_id: int | None = None,
    persist: bool = True,
) -> dict:
    bundle = load_suite_models()
    live = _fetch_open_meteo(lat, lng) if temp_c is None else None
    if live:
        t = live["temp_c"]
        r = live["rain_mm"]
        w = live["wind_kmh"]
        h = live["humidity_pct"]
        v = live["visibility_km"]
        input_source = "open_meteo_live"
    else:
        t = float(temp_c if temp_c is not None else 28.0)
        r = float(rain_mm if rain_mm is not None else 0.0)
        w = float(wind_kmh if wind_kmh is not None else 10.0)
        h = float(humidity_pct if humidity_pct is not None else 55.0)
        v = float(visibility_km if visibility_km is not None else 9.0)
        input_source = "manual_input" if temp_c is not None else "offline_conservative_default"

    hr = utcnow().hour
    vec = np.array([[t, r, w, h, v, hr]], dtype=float)
    clf = bundle["weather_clf"]
    probs = clf.predict_proba(vec)[0]
    cls_idx = int(np.argmax(probs))
    level = WEATHER_CLASSES[cls_idx]
    confidence = float(probs[cls_idx])

    reasons = []
    if t >= 39:
        reasons.append(f"Extreme heat ({t:.1f}°C) increases heatstroke/dehydration risk.")
    elif t <= 8:
        reasons.append(f"Cold conditions ({t:.1f}°C) increase hypothermia risk outdoors.")
    if r >= 10:
        reasons.append(f"Heavy rainfall ({r:.1f} mm) reduces traction and increases flooding risk.")
    if w >= 30:
        reasons.append(f"Strong winds ({w:.1f} km/h) may disrupt transport or outdoor activities.")
    if v <= 2.5:
        reasons.append(f"Low visibility ({v:.1f} km) increases road and navigation hazards.")
    if not reasons:
        reasons.append("Current weather parameters are within normal tourist comfort bounds.")

    explanation = " ".join(reasons)
    result = {
        "weather_risk_level": level,
        "confidence": round(confidence, 3),
        "conditions": {
            "temp_c": round(t, 1),
            "rain_mm": round(r, 1),
            "wind_kmh": round(w, 1),
            "humidity_pct": round(h, 1),
            "visibility_km": round(v, 1),
        },
        "input_source": input_source,
        "reasons": reasons,
        "explanation": explanation,
        "data_origin": bundle["data_origin"],
        "model_metrics": {"accuracy": bundle["metrics"]["weather_mlp_accuracy"]},
        "disclaimer": "Weather risk uses MLP neural classification on provided or Open-Meteo conditions.",
    }
    if persist:
        _persist_prediction(
            "weather_risk", level, confidence, explanation,
            result["conditions"], result, user_id=user_id, lat=lat, lng=lng, data_origin=bundle["data_origin"],
        )
    return result


# ----------------------- Module 6: Image Accident Detection ------------------

def extract_image_features(image_path: str) -> tuple[np.ndarray, dict]:
    """Extract 12 deterministic OpenCV computer-vision features from an image."""
    import cv2

    img = cv2.imread(image_path)
    if img is None:
        raise ValueError("Unable to decode uploaded image.")
    resized = cv2.resize(img, (256, 256), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)

    edges = cv2.Canny(gray, 80, 180)
    edge_density = float(np.mean(edges > 0))
    sobelx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    sobely = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    sobel_mean = float(np.mean(np.hypot(sobelx, sobely)))
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    red_mask = ((h_ch <= 10) | (h_ch >= 170)) & (s_ch > 90) & (v_ch > 60)
    orange_mask = (h_ch > 10) & (h_ch <= 26) & (s_ch > 110) & (v_ch > 100)
    dark_mask = v_ch < 55
    bright_mask = v_ch > 215

    red_ratio = float(np.mean(red_mask))
    orange_ratio = float(np.mean(orange_mask))
    dark_ratio = float(np.mean(dark_mask))
    bright_ratio = float(np.mean(bright_mask))

    hist = cv2.calcHist([gray], [0], None, [64], [0, 256]).flatten()
    hist_norm = hist / max(hist.sum(), 1.0)
    entropy = float(-np.sum(hist_norm[hist_norm > 0] * np.log2(hist_norm[hist_norm > 0])))
    sat_mean = float(np.mean(s_ch) / 255.0)

    high_contrast = float(np.mean(np.abs(gray.astype(np.float32) - np.mean(gray)) > 55))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    clutter = min(1.0, len(contours) / 250.0)
    texture_std = float(np.std(gray))

    vec = np.array([[
        edge_density, sobel_mean, laplacian_var, red_ratio, orange_ratio,
        dark_ratio, bright_ratio, entropy, sat_mean, high_contrast, clutter, texture_std,
    ]], dtype=float)
    summary = {
        "edge_density": round(edge_density, 3),
        "sobel_gradient": round(sobel_mean, 1),
        "red_alert_hue_ratio": round(red_ratio, 3),
        "flame_orange_ratio": round(orange_ratio, 3),
        "dark_smoke_ratio": round(dark_ratio, 3),
        "entropy": round(entropy, 2),
        "contour_clutter": round(clutter, 3),
    }
    return vec, summary


def analyze_accident_image(image_path: str, user_id: int | None = None, persist: bool = True) -> dict:
    """Run OpenCV feature extraction + MLP neural classifier on an uploaded incident image."""
    bundle = load_suite_models()
    vec, vis_summary = extract_image_features(image_path)
    probs = bundle["vision_clf"].predict_proba(vec)[0]
    idx = int(np.argmax(probs))
    label = ACCIDENT_CLASSES[idx]
    confidence = float(probs[idx])
    accident_detected = idx != 0
    severity = "Low" if idx == 0 else ("Critical" if confidence >= 0.72 else "High")
    explanation = (
        f"Image screened via OpenCV visual features + MLP neural classifier: "
        f"classified as '{label}' ({confidence * 100:.1f}% confidence). "
        f"Edge density={vis_summary['edge_density']}, red-hue={vis_summary['red_alert_hue_ratio']}, "
        f"amber/flame={vis_summary['flame_orange_ratio']}, clutter={vis_summary['contour_clutter']}."
    )
    result = {
        "predicted_class": label,
        "accident_detected": accident_detected,
        "severity": severity,
        "confidence": round(confidence, 3),
        "class_probabilities": {ACCIDENT_CLASSES[i]: round(float(p), 3) for i, p in enumerate(probs)},
        "visual_features": vis_summary,
        "explanation": explanation,
        "engine": "OpenCV + scikit-learn MLPClassifier" + (" (+ TensorFlow detected)" if bundle.get("tensorflow_available") else ""),
        "data_origin": bundle["data_origin"],
        "disclaimer": (
            "Automated visual screening is trained on synthetic feature distributions and MUST be "
            "confirmed by a human responder before operational action."
        ),
    }
    if persist:
        _persist_prediction(
            "accident_vision", label, confidence, explanation,
            vis_summary, result, user_id=user_id, data_origin=bundle["data_origin"],
        )
    return result


# ----------------------- Module 7: Emergency Classification ------------------

def classify_emergency_text(
    description: str,
    user_id: int | None = None,
    persist: bool = True,
) -> dict:
    bundle = load_suite_models()
    text = (description or "").strip()
    if not text:
        return {
            "category": "general",
            "severity": "High",
            "confidence": 0.5,
            "recommended_unit": "General Quick-Response Unit",
            "explanation": "No description supplied; defaulted to general high-priority triage.",
            "data_origin": bundle["data_origin"],
        }
    clf = bundle["triage_clf"]
    probs = clf.predict_proba([text])[0]
    classes = list(clf.classes_)
    idx = int(np.argmax(probs))
    category = classes[idx]
    confidence = float(probs[idx])

    lower = text.lower()
    critical_terms = ("unconscious", "bleeding", "heart", "knife", "gun", "fire", "crash", "trapped", "drowning", "अचेत", "खून")
    if any(t in lower for t in critical_terms) or category in ("medical", "accident") and confidence >= 0.55:
        severity = "Critical"
    elif category in ("crime", "harassment", "natural_hazard"):
        severity = "High"
    elif category == "lost":
        severity = "Medium"
    else:
        severity = "Medium"

    unit_map = {
        "medical": "Medical / Paramedic Rescue Unit",
        "crime": "Police Liaison & Rapid Response Unit",
        "accident": "Road Trauma & Rescue Unit",
        "lost": "Tourist Escort & Local Patrol",
        "harassment": "Women / Solo Safety Response Unit",
        "natural_hazard": "Disaster & Evacuation Team",
        "general": "General Quick-Response Unit",
    }
    explanation = (
        f"TF-IDF + LogisticRegression classified incident description as '{category}' "
        f"({confidence * 100:.0f}% confidence), severity={severity}."
    )
    result = {
        "category": category,
        "severity": severity,
        "confidence": round(confidence, 3),
        "recommended_unit": unit_map.get(category, "General Quick-Response Unit"),
        "explanation": explanation,
        "data_origin": bundle["data_origin"],
    }
    if persist:
        _persist_prediction(
            "emergency_class", f"{category}:{severity}", confidence, explanation,
            {"description_len": len(text)}, result, user_id=user_id, data_origin=bundle["data_origin"],
        )
    return result


# ----------------------- Module 8: Predictive Safety Score -------------------

def compute_tourist_safety_score(
    lat: float,
    lng: float,
    user_id: int | None = None,
    persist: bool = True,
) -> dict:
    """Compute composite 0-100 Predictive Tourist Safety Score (100 = safest)."""
    from .predictor import predict_risk

    crime = predict_risk(lat, lng, user_id)
    crowd = predict_crowd_density(lat, lng, user_id=user_id, persist=False)
    weather = predict_weather_risk(lat, lng, user_id=user_id, persist=False)

    # Convert crime risk score (0=safest, 100=most dangerous) into safety contribution
    location_safety = max(5.0, 100.0 - float(crime["risk_score"]))
    weather_penalty = {"Low": 0.0, "Moderate": 8.0, "High": 18.0, "Severe": 30.0}[weather["weather_risk_level"]]
    crowd_penalty = 10.0 if crowd["density_level"] in ("Low", "Overcrowded") else 0.0
    anomaly_penalty = 14.0 if crime["anomaly"]["unusual"] else 0.0

    readiness_bonus = 0.0
    safety_mode_active = False
    if user_id:
        user = db.session.get(User, user_id)
        contacts_cnt = EmergencyContact.query.filter_by(user_id=user_id).count()
        if contacts_cnt > 0:
            readiness_bonus += 5.0
        if user and user.location_sharing:
            readiness_bonus += 4.0
        if user and user.tourist_profile and (user.tourist_profile.women_safety_mode or user.tourist_profile.solo_traveler_mode):
            safety_mode_active = True

    raw_score = location_safety - weather_penalty - crowd_penalty - anomaly_penalty + readiness_bonus
    safety_score = round(float(np.clip(raw_score, 5.0, 99.0)), 1)
    risk_level = "Low" if safety_score >= 68 else ("Medium" if safety_score >= 42 else "High")
    confidence = round(float((crime["confidence"] + weather["confidence"] + crowd["confidence"]) / 3.0), 3)

    components = {
        "location_safety_base": round(location_safety, 1),
        "weather_penalty": weather_penalty,
        "crowd_penalty": crowd_penalty,
        "anomaly_penalty": anomaly_penalty,
        "readiness_bonus": readiness_bonus,
        "women_or_solo_mode": safety_mode_active,
        "crime_risk_score": crime["risk_score"],
        "weather_level": weather["weather_risk_level"],
        "crowd_level": crowd["density_level"],
    }
    explanation = (
        f"Composite Safety Score {safety_score}/100 ({risk_level} risk): "
        f"location base={location_safety:.0f}, weather={weather['weather_risk_level']}, "
        f"crowd={crowd['density_level']}"
        + (", anomaly detected" if anomaly_penalty else "")
        + "."
    )
    bundle = load_suite_models()
    result = {
        "safety_score": safety_score,
        "risk_level": risk_level,
        "confidence": confidence,
        "components": components,
        "crime_risk": crime,
        "weather_risk": weather,
        "crowd_density": crowd,
        "explanation": explanation,
        "data_origin": bundle["data_origin"],
        "disclaimer": crime["disclaimer"],
    }
    if persist and user_id:
        try:
            row = TouristSafetyScore(
                user_id=user_id,
                score=safety_score,
                risk_level=risk_level,
                confidence=confidence,
                components_json=json.dumps(components),
                data_origin=bundle["data_origin"],
                latitude=lat,
                longitude=lng,
            )
            db.session.add(row)
            db.session.commit()
        except Exception:
            db.session.rollback()
        _persist_prediction(
            "safety_score", f"{safety_score}/100 ({risk_level})", confidence, explanation,
            {"lat": lat, "lng": lng}, {"safety_score": safety_score, "risk_level": risk_level},
            user_id=user_id, lat=lat, lng=lng, data_origin=bundle["data_origin"],
        )
    return result
