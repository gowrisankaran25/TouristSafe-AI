"""Emergency SOS creation, voice/shake/offline sync, escalation, evidence upload and live tracking."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..ai_engine.predictor import predict_risk
from ..ai_engine.suite import analyze_accident_image, classify_emergency_text
from ..extensions import db
from ..models import (
    EmergencyContact,
    EmergencyEvidence,
    RescueAssignment,
    Role,
    SOSAlert,
    SOSStatus,
    utcnow,
)
from ..notifications.service import notify_escalation, notify_new_sos
from ..security import api_auth_required, rate_limit, save_secure_upload
from ..tourist.forms import SOSForm
from ..utils import audit, flash_form_errors, haversine_km, valid_coordinates

emergency_bp = Blueprint("emergency", __name__)


def _create_sos_record(
    user,
    lat: float,
    lng: float,
    accuracy: float | None = None,
    description: str = "",
    trigger_source: str = "manual",
    category_override: str = "",
    client_event_id: str | None = None,
    offline_queued_at: datetime | None = None,
) -> tuple[SOSAlert, dict, bool]:
    """Shared SOS creation helper with AI triage, risk snapshot, notifications and idempotency."""
    if client_event_id:
        existing = SOSAlert.query.filter_by(client_event_id=client_event_id).first()
        if existing:
            return existing, {"in_app_admins": 0, "emails": 0, "sms": 0, "skipped": 0}, True

    risk_category = "Unknown"
    try:
        risk_category = predict_risk(float(lat), float(lng), user.id)["risk_category"]
    except Exception:
        pass

    triage = {"category": "general", "severity": "High"}
    try:
        triage = classify_emergency_text(description, user_id=user.id, persist=True)
    except Exception:
        pass

    category = (category_override or triage.get("category") or "general").strip()[:32]
    severity = triage.get("severity") or ("Critical" if trigger_source in ("shake", "voice") else "High")
    if trigger_source in ("shake", "voice") and severity == "Medium":
        severity = "High"

    alert = SOSAlert(
        incident_id=SOSAlert.generate_incident_id(),
        user_id=user.id,
        latitude=float(lat),
        longitude=float(lng),
        accuracy=accuracy,
        description=(description or "").strip(),
        status=SOSStatus.PENDING.value,
        risk_category_at_alert=risk_category,
        emergency_category=category,
        severity_level=severity,
        trigger_source=trigger_source[:24],
        offline_queued_at=offline_queued_at,
        client_event_id=client_event_id[:64] if client_event_id else None,
    )
    db.session.add(alert)
    db.session.flush()

    # An SOS coordinate must not silently re-enable location sharing after the
    # tourist withdrew consent. The alert keeps its own coordinates, but the
    # live "last known location" field stays cleared.
    if getattr(user, "location_sharing", False):
        user.last_latitude = float(lat)
        user.last_longitude = float(lng)
        user.last_location_at = alert.reported_at
        user.last_location_accuracy = accuracy

    summary = notify_new_sos(alert)
    db.session.add(audit(
        "sos_created",
        "sos_alert",
        alert.incident_id,
        f"Status={alert.status}; source={trigger_source}; cat={category}; sev={severity}; notifications={summary}",
        actor_id=user.id,
    ))
    return alert, summary, False


def evaluate_escalations(threshold_minutes: int | None = None) -> list[dict]:
    """Escalate unacknowledged Pending SOS alerts older than the SLA threshold."""
    mins = threshold_minutes if threshold_minutes is not None else int(
        current_app.config.get("SOS_ESCALATION_MINUTES", 5)
    )
    cutoff = utcnow() - timedelta(minutes=max(1, mins))
    stale = SOSAlert.query.filter(
        SOSAlert.status == SOSStatus.PENDING.value,
        SOSAlert.reported_at <= cutoff,
    ).all()
    escalated_list = []
    for alert in stale:
        # Escalate once per window, up to level 3
        if alert.escalated_at and alert.escalated_at.replace(tzinfo=timezone.utc) > cutoff:
            continue
        if alert.escalation_level >= 3:
            continue
        alert.escalated = True
        alert.escalation_level += 1
        alert.escalated_at = utcnow()
        notify_escalation(alert)
        db.session.add(audit(
            "sos_escalated",
            "sos_alert",
            alert.incident_id,
            f"Escalated to level {alert.escalation_level} (unacknowledged > {mins} min)",
        ))
        escalated_list.append({
            "alert_id": alert.id,
            "incident_id": alert.incident_id,
            "escalation_level": alert.escalation_level,
        })
    if escalated_list:
        db.session.commit()
    return escalated_list


@emergency_bp.route("/tourist/sos")
@login_required
def sos_page():
    form = SOSForm()
    alerts = (
        SOSAlert.query.filter_by(user_id=current_user.id)
        .order_by(SOSAlert.reported_at.desc()).limit(6).all()
    )
    return render_template(
        "tourist/sos.html",
        form=form,
        alerts=alerts,
        has_coords=current_user.has_location,
        contacts=EmergencyContact.query.filter_by(user_id=current_user.id).count(),
    )


@emergency_bp.route("/emergency/sos", methods=["POST"])
@login_required
@rate_limit(limit=30, scope="sos_submit")
def send_sos():
    if not current_user.is_tourist:
        flash("Only tourist accounts can raise an SOS alert.", "danger")
        return redirect(url_for("tourist.dashboard"))
    form = SOSForm()
    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(url_for("emergency.sos_page"))

    lat, lng = form.latitude.data, form.longitude.data
    if not valid_coordinates(lat, lng):
        if current_user.has_location:
            lat, lng = current_user.last_latitude, current_user.last_longitude
        else:
            flash(
                "We could not obtain your GPS location. Please enable browser location access and try again, "
                "or call 112 (India) immediately if you are in danger.",
                "danger",
            )
            return redirect(url_for("emergency.sos_page"))

    try:
        accuracy = float(form.accuracy.data) if form.accuracy.data else current_user.last_location_accuracy
    except (TypeError, ValueError):
        accuracy = current_user.last_location_accuracy

    trigger_source = (request.form.get("trigger_source") or "manual").strip()[:24]
    category_override = (request.form.get("emergency_category") or "").strip()[:32]

    alert, summary, _ = _create_sos_record(
        current_user,
        float(lat),
        float(lng),
        accuracy=accuracy,
        description=(form.description.data or "").strip(),
        trigger_source=trigger_source,
        category_override=category_override,
    )

    # Optional evidence attachment submitted with SOS
    evidence_file = request.files.get("evidence_file")
    if evidence_file and evidence_file.filename:
        try:
            meta = save_secure_upload(evidence_file, subfolder="evidence")
            ai_json = "{}"
            if meta["is_image"]:
                ai_json = json.dumps(analyze_accident_image(meta["abs_path"], user_id=current_user.id))
            db.session.add(EmergencyEvidence(
                sos_alert_id=alert.id,
                uploaded_by_id=current_user.id,
                evidence_type="photo" if meta["is_image"] else "document",
                file_path=meta["rel_path"],
                original_filename=meta["original_filename"],
                mime_type=meta["mime_type"],
                file_size=meta["size"],
                ai_accident_analysis_json=ai_json,
                notes="Attached during SOS submission",
            ))
        except ValueError as exc:
            flash(f"SOS sent, but evidence attachment was skipped: {exc}", "warning")

    db.session.commit()
    flash(
        f"Emergency alert {alert.incident_id} recorded ({alert.emergency_category}, {alert.severity_level}). "
        f"In-app admin notifications: {summary['in_app_admins']}. "
        "Your emergency contacts will be contacted only through configured services. "
        "If you are in immediate danger, call 112 (India) now.",
        "danger",
    )
    return redirect(url_for("emergency.alert_detail", alert_id=alert.id))


@emergency_bp.route("/api/emergency/sos", methods=["POST"])
@api_auth_required(Role.TOURIST.value)
@rate_limit(limit=30, scope="api_sos")
def api_send_sos():
    """Programmatic / Voice / Shake / One-Tap SOS endpoint."""
    data = request.get_json(silent=True) or {}
    if not data.get("confirm", True):
        return jsonify({"error": "SOS confirmation is required."}), 400
    lat = data.get("latitude", current_user.last_latitude)
    lng = data.get("longitude", current_user.last_longitude)
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Valid GPS coordinates are required."}), 400
    try:
        accuracy = float(data["accuracy"]) if data.get("accuracy") is not None else current_user.last_location_accuracy
    except (TypeError, ValueError):
        accuracy = current_user.last_location_accuracy

    queued_at = None
    if data.get("offline_queued_at"):
        try:
            queued_at = datetime.fromisoformat(str(data["offline_queued_at"]).replace("Z", "+00:00"))
        except ValueError:
            queued_at = utcnow()

    alert, summary, duplicate = _create_sos_record(
        current_user,
        float(lat),
        float(lng),
        accuracy=accuracy,
        description=str(data.get("description") or "")[:500],
        trigger_source=str(data.get("trigger_source") or "one_tap")[:24],
        category_override=str(data.get("emergency_category") or "")[:32],
        client_event_id=str(data.get("client_event_id")) if data.get("client_event_id") else None,
        offline_queued_at=queued_at,
    )
    db.session.commit()
    return jsonify({
        "alert_id": alert.id,
        "incident_id": alert.incident_id,
        "status": alert.status,
        "category": alert.emergency_category,
        "severity": alert.severity_level,
        "trigger_source": alert.trigger_source,
        "duplicate": duplicate,
        "notifications": summary,
        "detail_url": url_for("emergency.alert_detail", alert_id=alert.id),
    }), (200 if duplicate else 201)


@emergency_bp.route("/api/emergency/sync-offline", methods=["POST"])
@api_auth_required(Role.TOURIST.value)
@rate_limit(limit=30, scope="offline_sync")
def api_sync_offline_sos():
    """Synchronise offline-queued SOS alerts once connectivity returns.

    The response reports exactly which client event IDs were accepted so the
    browser can remove only those entries from its local queue. Invalid events
    stay queued instead of being silently discarded.
    """
    data = request.get_json(silent=True) or {}
    events = data.get("events") or []
    if not isinstance(events, list) or len(events) > 20:
        return jsonify({"error": "Provide a list of up to 20 offline SOS events."}), 400

    synced = []
    accepted_ids = []
    rejected_ids = []
    allowed_sources = {"manual", "one_tap", "voice", "shake", "offline_sync"}
    for item in events:
        if not isinstance(item, dict):
            rejected_ids.append("")
            continue
        client_event_id = str(item.get("client_event_id") or "")[:64]
        lat = item.get("latitude", current_user.last_latitude)
        lng = item.get("longitude", current_user.last_longitude)
        if not valid_coordinates(lat, lng):
            rejected_ids.append(client_event_id)
            continue
        queued_at = utcnow()
        if item.get("queued_at"):
            try:
                queued_at = datetime.fromisoformat(str(item["queued_at"]).replace("Z", "+00:00"))
            except ValueError:
                pass
        source = str(item.get("trigger_source") or "offline_sync")[:24]
        if source not in allowed_sources:
            source = "offline_sync"
        alert, _, duplicate = _create_sos_record(
            current_user,
            float(lat),
            float(lng),
            accuracy=item.get("accuracy"),
            description=str(item.get("description") or "Offline queued emergency SOS")[:500],
            trigger_source=source,
            category_override=str(item.get("category") or "")[:32],
            client_event_id=client_event_id or None,
            offline_queued_at=queued_at,
        )
        synced.append({
            "incident_id": alert.incident_id,
            "alert_id": alert.id,
            "client_event_id": client_event_id,
            "duplicate": duplicate,
        })
        if client_event_id:
            accepted_ids.append(client_event_id)
    db.session.commit()
    return jsonify({
        "synced": synced,
        "count": len(synced),
        "accepted_event_ids": accepted_ids,
        "rejected_event_ids": rejected_ids,
    })


@emergency_bp.route("/emergency/alerts/<int:alert_id>/evidence", methods=["POST"])
@login_required
def upload_evidence(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        flash("Alert not found.", "danger")
        return redirect(url_for("emergency.alert_history"))
    allowed = (
        alert.user_id == current_user.id
        or current_user.is_admin
        or (current_user.is_rescue and current_user.team_id and alert.rescue_team_id == current_user.team_id)
    )
    if not allowed:
        flash("Access denied.", "danger")
        return redirect(url_for("emergency.alert_history"))

    file = request.files.get("evidence_file")
    if not file:
        flash("Choose a file to upload.", "warning")
        return redirect(request.referrer or url_for("emergency.alert_detail", alert_id=alert.id))
    try:
        meta = save_secure_upload(file, subfolder="evidence")
        ai_result = {}
        if meta["is_image"]:
            ai_result = analyze_accident_image(meta["abs_path"], user_id=current_user.id)
        ev_type = (
            "rescue_photo" if current_user.is_rescue and meta["is_image"]
            else ("photo" if meta["is_image"] else ("audio" if meta["mime_type"].startswith("audio/") else "document"))
        )
        item = EmergencyEvidence(
            sos_alert_id=alert.id,
            uploaded_by_id=current_user.id,
            evidence_type=ev_type,
            file_path=meta["rel_path"],
            original_filename=meta["original_filename"],
            mime_type=meta["mime_type"],
            file_size=meta["size"],
            ai_accident_analysis_json=json.dumps(ai_result) if ai_result else "{}",
            notes=(request.form.get("notes") or "").strip()[:500],
        )
        db.session.add(item)
        db.session.add(audit("evidence_uploaded", "sos_alert", alert.incident_id, f"type={ev_type}, file={meta['original_filename']}"))
        db.session.commit()
        msg = "Evidence uploaded securely."
        if ai_result:
            msg += f" AI Image Screening: {ai_result['predicted_class']} ({int(ai_result['confidence'] * 100)}%)."
        flash(msg, "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    return redirect(request.referrer or url_for("emergency.alert_detail", alert_id=alert.id))


@emergency_bp.route("/api/emergency/escalate-check", methods=["POST"])
@api_auth_required(Role.ADMIN.value)
def api_escalate_check():
    escalated = evaluate_escalations()
    return jsonify({"escalated": escalated, "count": len(escalated)})


@emergency_bp.route("/api/emergency/<int:alert_id>/tracking")
@api_auth_required()
def api_alert_tracking(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        return jsonify({"error": "Alert not found"}), 404
    allowed = (
        alert.user_id == current_user.id
        or current_user.is_admin
        or (current_user.is_rescue and current_user.team_id and alert.rescue_team_id == current_user.team_id)
    )
    if not allowed:
        return jsonify({"error": "Forbidden"}), 403

    team_data = None
    if alert.rescue_team:
        t = alert.rescue_team
        t_lat = t.current_latitude if t.current_latitude is not None else t.latitude
        t_lng = t.current_longitude if t.current_longitude is not None else t.longitude
        dist = round(haversine_km(t_lat, t_lng, alert.latitude, alert.longitude), 2) if (t_lat and t_lng) else None
        eta = max(2, round(dist * 3)) if dist is not None else None
        team_data = {
            "id": t.id,
            "name": t.name,
            "team_code": t.team_code,
            "phone": t.phone,
            "availability": t.availability,
            "lat": t_lat,
            "lng": t_lng,
            "distance_km": dist,
            "eta_minutes": eta,
            "last_location_at": t.last_location_at.isoformat() if t.last_location_at else None,
        }

    latest_assignment = (
        RescueAssignment.query.filter_by(sos_alert_id=alert.id)
        .order_by(RescueAssignment.created_at.desc())
        .first()
    )
    return jsonify({
        "alert_id": alert.id,
        "incident_id": alert.incident_id,
        "status": alert.status,
        "escalated": alert.escalated,
        "escalation_level": alert.escalation_level,
        "latitude": alert.latitude,
        "longitude": alert.longitude,
        "reported_at": alert.reported_at.isoformat(),
        "acknowledged_at": alert.acknowledged_at.isoformat() if alert.acknowledged_at else None,
        "assigned_at": alert.assigned_at.isoformat() if alert.assigned_at else None,
        "resolved_at": alert.resolved_at.isoformat() if alert.resolved_at else None,
        "rescue_team": team_data,
        "assignment_status": latest_assignment.status if latest_assignment else None,
    })


@emergency_bp.route("/tourist/alerts")
@login_required
def alert_history():
    alerts = (
        SOSAlert.query.filter_by(user_id=current_user.id)
        .order_by(SOSAlert.reported_at.desc()).all()
    )
    return render_template("tourist/alerts.html", alerts=alerts)


@emergency_bp.route("/tourist/alerts/<int:alert_id>")
@login_required
def alert_detail(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert or (alert.user_id != current_user.id and not current_user.is_admin):
        flash("Alert not found or you do not have access.", "danger")
        return redirect(url_for("emergency.alert_history"))
    notes = [n for n in alert.notifications if n.channel == "sms"]
    evidence = EmergencyEvidence.query.filter_by(sos_alert_id=alert.id).order_by(EmergencyEvidence.created_at.desc()).all()
    latest_assignment = (
        RescueAssignment.query.filter_by(sos_alert_id=alert.id)
        .order_by(RescueAssignment.created_at.desc())
        .first()
    )
    parsed_evidence = []
    for ev in evidence:
        ai_info = {}
        try:
            ai_info = json.loads(ev.ai_accident_analysis_json or "{}")
        except Exception:
            ai_info = {}
        parsed_evidence.append({"item": ev, "ai": ai_info})
    return render_template(
        "tourist/alert_detail.html",
        alert=alert,
        sms_notifications=notes,
        evidence_list=parsed_evidence,
        latest_assignment=latest_assignment,
    )
