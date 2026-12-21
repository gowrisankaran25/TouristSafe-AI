"""JSON APIs for the 8-module AI Intelligence Suite, map zones, heatmaps and live admin feeds."""
from __future__ import annotations

import os
from datetime import timedelta

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from ..models import (
    AIPrediction,
    LocationHistory,
    RescueTeam,
    RiskZone,
    Role,
    SafeZone,
    SOSAlert,
    TouristSafetyScore,
    User,
    utcnow,
)
from ..security import api_auth_required, rate_limit, save_secure_upload
from ..utils import api_role_required, audit, valid_coordinates
from .predictor import clear_model_cache, predict_risk, train_model
from .suite import (
    _persist_prediction,
    analyze_accident_image,
    classify_emergency_text,
    compute_tourist_safety_score,
    predict_crowd_density,
    predict_weather_risk,
    recommend_safe_route,
)

ai_bp = Blueprint("ai", __name__)


@ai_bp.route("/api/risk/predict", methods=["POST"])
@api_auth_required()
@rate_limit(scope="ai_predict")
def api_predict_risk():
    data = request.get_json(silent=True) or {}
    lat, lng = data.get("latitude", data.get("lat")), data.get("longitude", data.get("lng"))
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Valid latitude and longitude are required."}), 400
    try:
        result = predict_risk(float(lat), float(lng), current_user.id)
        _persist_prediction(
            "crime_risk",
            f"{result['risk_category']} ({result['risk_score']}/100)",
            result["confidence"],
            "; ".join(result["reasons"]),
            {"lat": float(lat), "lng": float(lng)},
            {"risk_score": result["risk_score"], "risk_category": result["risk_category"]},
            user_id=current_user.id,
            lat=float(lat),
            lng=float(lng),
            data_origin=result.get("data_origin", "demo_synthetic"),
        )
    except Exception as exc:
        current_app.logger.error("Risk prediction failed: %s", type(exc).__name__)
        return jsonify({"error": "Risk prediction is temporarily unavailable."}), 503
    return jsonify(result)


@ai_bp.route("/api/ai/crowd-density", methods=["POST"])
@api_auth_required()
@rate_limit(scope="ai_crowd")
def api_crowd_density():
    data = request.get_json(silent=True) or {}
    lat, lng = data.get("latitude", data.get("lat")), data.get("longitude", data.get("lng"))
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Valid latitude and longitude are required."}), 400
    hour = data.get("hour")
    zone_category = str(data.get("zone_category", "tourist"))[:32]
    try:
        weather_code = int(data.get("weather_code", 0))
    except (TypeError, ValueError):
        weather_code = 0
    return jsonify(
        predict_crowd_density(
            float(lat),
            float(lng),
            hour=int(hour) if hour is not None and str(hour).isdigit() else None,
            zone_category=zone_category,
            weather_code=max(0, min(2, weather_code)),
            user_id=current_user.id,
        )
    )


@ai_bp.route("/api/ai/safe-route", methods=["POST"])
@api_auth_required()
@rate_limit(scope="ai_route")
def api_safe_route():
    data = request.get_json(silent=True) or {}
    s_lat = data.get("start_lat", current_user.last_latitude)
    s_lng = data.get("start_lng", current_user.last_longitude)
    e_lat = data.get("end_lat")
    e_lng = data.get("end_lng")
    if not valid_coordinates(s_lat, s_lng) or not valid_coordinates(e_lat, e_lng):
        return jsonify({"error": "Valid start and destination coordinates are required."}), 400
    return jsonify(
        recommend_safe_route(
            float(s_lat), float(s_lng), float(e_lat), float(e_lng), user_id=current_user.id
        )
    )


@ai_bp.route("/api/ai/weather-risk", methods=["POST"])
@api_auth_required()
@rate_limit(scope="ai_weather")
def api_weather_risk():
    data = request.get_json(silent=True) or {}
    lat = data.get("latitude", current_user.last_latitude or 26.9124)
    lng = data.get("longitude", current_user.last_longitude or 75.7873)
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Valid coordinates are required."}), 400

    def _opt_float(key):
        val = data.get(key)
        if val is None or val == "":
            return None
        return float(val)

    try:
        return jsonify(
            predict_weather_risk(
                float(lat),
                float(lng),
                temp_c=_opt_float("temp_c"),
                rain_mm=_opt_float("rain_mm"),
                wind_kmh=_opt_float("wind_kmh"),
                humidity_pct=_opt_float("humidity_pct"),
                visibility_km=_opt_float("visibility_km"),
                user_id=current_user.id,
            )
        )
    except (TypeError, ValueError):
        return jsonify({"error": "Weather fields must be numeric."}), 400


@ai_bp.route("/api/ai/accident-detect", methods=["POST"])
@api_auth_required()
@rate_limit(limit=30, scope="ai_vision")
def api_accident_detect():
    file = request.files.get("image")
    if not file:
        return jsonify({"error": "Upload an image file under field name 'image'."}), 400
    try:
        meta = save_secure_upload(
            file,
            subfolder="evidence",
            allowed_extensions=set(current_app.config.get("ALLOWED_IMAGE_EXTENSIONS", {"png", "jpg", "jpeg", "webp"})),
        )
        analysis = analyze_accident_image(meta["abs_path"], user_id=current_user.id)
        analysis["file_url"] = f"/static/{meta['rel_path']}"
        return jsonify(analysis)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        current_app.logger.error("Accident vision failed: %s", type(exc).__name__)
        return jsonify({"error": "Unable to analyze uploaded image."}), 500


@ai_bp.route("/api/ai/classify-emergency", methods=["POST"])
@api_auth_required()
def api_classify_emergency():
    data = request.get_json(silent=True) or {}
    text = (data.get("description") or data.get("text") or "").strip()
    if len(text) > 2000:
        return jsonify({"error": "Description too long (max 2000 chars)."}), 400
    return jsonify(classify_emergency_text(text, user_id=current_user.id))


@ai_bp.route("/api/ai/safety-score", methods=["POST"])
@api_auth_required()
def api_safety_score():
    data = request.get_json(silent=True) or {}
    lat = data.get("latitude", current_user.last_latitude or 26.9124)
    lng = data.get("longitude", current_user.last_longitude or 75.7873)
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Valid coordinates are required."}), 400
    return jsonify(compute_tourist_safety_score(float(lat), float(lng), user_id=current_user.id))


@ai_bp.route("/api/ai/predictions")
@api_auth_required()
def api_prediction_history():
    query = AIPrediction.query
    if not current_user.is_admin:
        query = query.filter_by(user_id=current_user.id)
    pred_type = request.args.get("type", "").strip()
    if pred_type:
        query = query.filter_by(prediction_type=pred_type)
    rows = query.order_by(AIPrediction.created_at.desc()).limit(50).all()
    scores = (
        TouristSafetyScore.query.filter_by(user_id=current_user.id)
        .order_by(TouristSafetyScore.calculated_at.desc())
        .limit(15)
        .all()
    )
    return jsonify({
        "predictions": [{
            "id": r.id,
            "type": r.prediction_type,
            "label": r.predicted_label,
            "confidence": r.confidence,
            "explanation": r.explanation,
            "data_origin": r.data_origin,
            "model_version": r.model_version,
            "created_at": r.created_at.isoformat(),
        } for r in rows],
        "safety_scores": [{
            "score": s.score,
            "risk_level": s.risk_level,
            "data_origin": s.data_origin,
            "calculated_at": s.calculated_at.isoformat(),
        } for s in scores],
    })


@ai_bp.route("/api/zones.json")
@api_auth_required()
def api_zones():
    safe = [z.to_dict() for z in SafeZone.query.filter_by(is_active=True).order_by(SafeZone.name).all()]
    risk = [z.to_dict() for z in RiskZone.query.filter_by(is_active=True).order_by(RiskZone.name).all()]
    return jsonify({"safe_zones": safe, "risk_zones": risk})


@ai_bp.route("/api/admin/locations.json")
@api_role_required(Role.ADMIN.value, Role.RESCUE.value)
def api_live_locations():
    """Return consented tourist positions plus active rescue team locations."""
    cutoff = utcnow() - timedelta(minutes=10)
    users = User.query.filter(
        User.role == Role.TOURIST.value,
        User.is_active.is_(True),
        User.location_sharing.is_(True),
        User.last_latitude.isnot(None),
        User.last_longitude.isnot(None),
        User.last_location_at >= cutoff,
    ).all()
    teams = RescueTeam.query.all()
    return jsonify({
        "tourists": [{
            "id": u.id,
            "name": u.display_name,
            "username": u.username,
            "lat": u.last_latitude,
            "lng": u.last_longitude,
            "accuracy": u.last_location_accuracy,
            "updated_at": u.last_location_at.isoformat() if u.last_location_at else None,
        } for u in users],
        "rescue_teams": [{
            "id": t.id,
            "name": t.name,
            "team_code": t.team_code,
            "availability": t.availability,
            "lat": t.current_latitude if t.current_latitude is not None else t.latitude,
            "lng": t.current_longitude if t.current_longitude is not None else t.longitude,
            "updated_at": t.last_location_at.isoformat() if t.last_location_at else None,
        } for t in teams if (t.current_latitude is not None or t.latitude is not None)],
        "count": len(users),
    })


@ai_bp.route("/api/admin/heatmap.json")
@api_role_required(Role.ADMIN.value, Role.RESCUE.value)
def api_admin_heatmap():
    """Provide spatial coordinates & intensities for tourist & emergency heatmaps."""
    alerts = SOSAlert.query.order_by(SOSAlert.reported_at.desc()).limit(200).all()
    locs = LocationHistory.query.order_by(LocationHistory.recorded_at.desc()).limit(250).all()
    alert_points = [
        [a.latitude, a.longitude, 1.0 if a.is_active else 0.6]
        for a in alerts
    ]
    tourist_points = [[h.latitude, h.longitude, 0.45] for h in locs]
    return jsonify({"alert_points": alert_points, "tourist_points": tourist_points})


@ai_bp.route("/api/tourist/heatmap.json")
@api_auth_required()
def api_tourist_heatmap():
    """Anonymised aggregated risk & hotspot intensity points for tourist map layer."""
    zones = RiskZone.query.filter_by(is_active=True).all()
    points = [
        [z.latitude, z.longitude, 0.9 if z.risk_level == "High" else (0.6 if z.risk_level == "Medium" else 0.3)]
        for z in zones
    ]
    return jsonify({"points": points, "data_origin": "sample_zone_aggregation"})


@ai_bp.route("/api/admin/retrain-model", methods=["POST"])
@api_role_required(Role.ADMIN.value)
def api_retrain_model():
    from ..extensions import db

    verified_csv = None
    try:
        if "dataset" in request.files and request.files["dataset"].filename:
            folder = current_app.config.get("DATASET_UPLOAD_FOLDER") or os.path.join(
                current_app.instance_path, "datasets"
            )
            stored = save_secure_upload(
                request.files["dataset"],
                subfolder="datasets",
                allowed_extensions={"csv"},
                folder=folder,
            )
            verified_csv = stored["abs_path"]
        clear_model_cache()
        result = train_model(verified_csv=verified_csv)
        db.session.add(audit(
            "ai_model_retrained", "ai_model", result["data_origin"],
            f"samples={result['samples']}, acc={result['accuracy']}",
        ))
        db.session.commit()
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"Training failed: {type(exc).__name__}"}), 500
    msg = (
        "Models retrained using the uploaded validated dataset."
        if verified_csv
        else "Models retrained on the deterministic sample dataset."
    )
    return jsonify({"message": msg, **result})
