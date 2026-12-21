"""Tourist dashboard, Safety ID, medical card, contacts, geofencing and GPS tracking."""
from __future__ import annotations

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..ai_engine.predictor import predict_risk
from ..ai_engine.suite import compute_tourist_safety_score
from ..extensions import db, socketio
from ..models import (
    AIPrediction,
    EmergencyContact,
    GeofenceEvent,
    LocationHistory,
    Notification,
    RiskZone,
    Role,
    SafeZone,
    SOSAlert,
    TouristProfile,
    TouristSafetyScore,
    utcnow,
)
from ..notifications.service import notify_geofence_event, unread_count
from ..qr_utils import generate_qr_svg
from ..security import api_auth_required
from ..utils import audit, flash_form_errors, haversine_km, nearby_zones, valid_coordinates
from .forms import ContactForm, LocationSharingForm

tourist_bp = Blueprint("tourist", __name__)


def _evaluate_geofences(user, lat: float, lng: float) -> list[dict]:
    """Evaluate active zones using state transitions (entry, exit and re-entry).

    Only the most recent event per zone is loaded, so repeated GPS pings inside
    the same zone never create duplicate alerts, and leaving a zone resets the
    state so the next entry is reported again.
    """
    triggered = []
    last_events: dict[tuple[str, int], GeofenceEvent] = {}
    for event in (
        GeofenceEvent.query.filter_by(user_id=user.id)
        .order_by(GeofenceEvent.created_at.desc(), GeofenceEvent.id.desc())
        .all()
    ):
        last_events.setdefault((event.zone_type, event.zone_id), event)

    def _last(z_type: str, z_id: int):
        return last_events.get((z_type, z_id))

    def _record(z_type: str, zone, event_type: str, distance_m: float) -> None:
        db.session.add(GeofenceEvent(
            user_id=user.id,
            zone_type=z_type,
            zone_id=zone.id,
            zone_name=zone.name,
            event_type=event_type,
            latitude=lat,
            longitude=lng,
            distance_m=round(distance_m, 1),
        ))

    for rz in RiskZone.query.filter_by(is_active=True).all():
        dist_m = haversine_km(lat, lng, rz.latitude, rz.longitude) * 1000.0
        z_type = "restricted" if getattr(rz, "is_restricted", False) else "risk"
        inside = dist_m <= rz.radius_m
        last = _last(z_type, rz.id)

        if inside:
            if last is None or last.event_type == "exited":
                ev_type = "restricted_alert" if z_type == "restricted" else "entered"
                _record(z_type, rz, ev_type, dist_m)
                notify_geofence_event(user, rz.name, z_type, ev_type)
                db.session.add(audit(
                    "geofence_triggered",
                    f"{z_type}_zone",
                    rz.id,
                    f"Entered {rz.name} ({round(dist_m)} m from center)",
                    actor_id=user.id,
                ))
            triggered.append({
                "zone_type": z_type,
                "zone_name": rz.name,
                "risk_level": rz.risk_level,
                "is_restricted": bool(getattr(rz, "is_restricted", False)),
                "advice": rz.advice,
                "distance_m": round(dist_m, 1),
            })
        elif last is not None and last.event_type in ("entered", "restricted_alert"):
            _record(z_type, rz, "exited", dist_m)
            db.session.add(audit(
                "geofence_exited",
                f"{z_type}_zone",
                rz.id,
                f"Left {rz.name} ({round(dist_m)} m from center)",
                actor_id=user.id,
            ))

    for sz in SafeZone.query.filter_by(is_active=True).all():
        dist_m = haversine_km(lat, lng, sz.latitude, sz.longitude) * 1000.0
        inside = dist_m <= sz.radius_m
        last = _last("safe", sz.id)

        if inside:
            if last is None or last.event_type == "exited":
                _record("safe", sz, "entered", dist_m)
                notify_geofence_event(user, sz.name, "safe", "entered")
            triggered.append({
                "zone_type": "safe",
                "zone_name": sz.name,
                "category": sz.category,
                "distance_m": round(dist_m, 1),
            })
        elif last is not None and last.event_type == "entered":
            _record("safe", sz, "exited", dist_m)

    return triggered


@tourist_bp.route("/tourist/dashboard")
@login_required
def dashboard():
    if not current_user.is_tourist:
        return redirect(url_for("admin.dashboard" if current_user.is_admin else "rescue.dashboard"))
    profile = current_user.ensure_tourist_profile()
    db.session.commit()

    risk = None
    safety_summary = None
    nearby_risks = []
    recommendations = [
        "Save 112 in your phone for immediate danger in India.",
        "Add at least one emergency contact and enable location sharing before you travel.",
        "Check the map for verified safe zones near your destination.",
    ]
    if current_user.has_location:
        try:
            safety_summary = compute_tourist_safety_score(
                current_user.last_latitude, current_user.last_longitude, current_user.id, persist=False
            )
            risk = safety_summary["crime_risk"]
            recommendations = risk["recommendations"] + recommendations[:1]
        except Exception:
            try:
                risk = predict_risk(current_user.last_latitude, current_user.last_longitude, current_user.id)
                recommendations = risk["recommendations"] + recommendations[:1]
            except Exception:
                risk = None
        nearby_risks = nearby_zones(
            RiskZone.query.filter_by(is_active=True).all(),
            current_user.last_latitude,
            current_user.last_longitude,
            radius_km=6,
        )
    recent_alerts = (
        SOSAlert.query.filter_by(user_id=current_user.id)
        .order_by(SOSAlert.reported_at.desc()).limit(5).all()
    )
    geofence_events = (
        GeofenceEvent.query.filter_by(user_id=current_user.id)
        .order_by(GeofenceEvent.created_at.desc()).limit(5).all()
    )
    return render_template(
        "tourist/dashboard.html",
        risk=risk,
        safety_summary=safety_summary,
        profile=profile,
        nearby_risks=nearby_risks,
        recent_alerts=recent_alerts,
        geofence_events=geofence_events,
        recommendations=recommendations,
        contacts_count=EmergencyContact.query.filter_by(user_id=current_user.id).count(),
        unread=unread_count(current_user.id),
        latest_location=(
            LocationHistory.query.filter_by(user_id=current_user.id)
            .order_by(LocationHistory.recorded_at.desc()).first()
        ),
    )


# --------------------------- Safety ID & Mobile Tools ----------------------

@tourist_bp.route("/tourist/safety-id")
@login_required
def safety_id():
    if not current_user.is_tourist:
        return redirect(url_for("tourist.dashboard"))
    profile = current_user.ensure_tourist_profile()
    db.session.commit()
    verify_payload = f"{profile.digital_safety_id}|{current_user.display_name}|{profile.qr_token[:12]}"
    qr_svg = generate_qr_svg(verify_payload)
    reg_url = url_for("auth.register", qr=profile.digital_safety_id, _external=True)
    reg_qr_svg = generate_qr_svg(reg_url) if len(reg_url.encode("utf-8")) <= 130 else generate_qr_svg(f"TSAFE-REG:{profile.digital_safety_id}")
    family_url = url_for("tourist.family_track", token=profile.family_share_token, _external=True)
    contacts = EmergencyContact.query.filter_by(user_id=current_user.id).order_by(EmergencyContact.is_primary.desc()).all()
    return render_template(
        "tourist/safety_id.html",
        profile=profile,
        qr_svg=qr_svg,
        reg_qr_svg=reg_qr_svg,
        reg_url=reg_url,
        family_url=family_url,
        contacts=contacts,
    )


@tourist_bp.route("/tourist/medical-card", methods=["POST"])
@login_required
def update_medical_card():
    if not current_user.is_tourist:
        return redirect(url_for("tourist.dashboard"))
    profile = current_user.ensure_tourist_profile()
    blood = (request.form.get("blood_group") or "").strip()[:8]
    current_user.blood_group = blood
    current_user.medical_notes = (request.form.get("medical_notes") or "").strip()[:500]
    profile.allergies = (request.form.get("allergies") or "").strip()[:500]
    profile.medications = (request.form.get("medications") or "").strip()[:500]
    profile.emergency_conditions = (request.form.get("emergency_conditions") or "").strip()[:500]
    profile.home_country = (request.form.get("home_country") or "").strip()[:80]
    profile.passport_hint = (request.form.get("passport_hint") or "").strip()[:64]
    profile.insurance_info = (request.form.get("insurance_info") or "").strip()[:160]
    db.session.add(audit("medical_card_updated", "tourist_profile", profile.digital_safety_id, "Medical card updated"))
    db.session.commit()
    flash("Emergency Medical Card & Digital Safety ID updated.", "success")
    return redirect(url_for("tourist.safety_id"))


@tourist_bp.route("/tourist/safety-mode", methods=["POST"])
@login_required
def update_safety_mode():
    if not current_user.is_tourist:
        return redirect(url_for("tourist.dashboard"))
    profile = current_user.ensure_tourist_profile()
    action = request.form.get("action", "settings")
    if action == "checkin":
        profile.last_check_in_at = utcnow()
        db.session.add(audit("tourist_safe_checkin", "tourist_profile", profile.digital_safety_id, "Confirmed safe check-in"))
        db.session.commit()
        flash("Safe check-in recorded.", "success")
        return redirect(request.referrer or url_for("tourist.dashboard"))

    profile.women_safety_mode = request.form.get("women_safety_mode") in ("on", "true", "1", "y")
    profile.solo_traveler_mode = request.form.get("solo_traveler_mode") in ("on", "true", "1", "y")
    profile.family_share_enabled = request.form.get("family_share_enabled") in ("on", "true", "1", "y")
    try:
        interval = int(request.form.get("check_in_interval_min", profile.check_in_interval_min or 30))
        profile.check_in_interval_min = max(5, min(240, interval))
    except (TypeError, ValueError):
        pass
    db.session.add(audit(
        "safety_mode_updated",
        "tourist_profile",
        profile.digital_safety_id,
        f"women={profile.women_safety_mode}, solo={profile.solo_traveler_mode}, family={profile.family_share_enabled}",
    ))
    db.session.commit()
    flash("Safety mode preferences saved.", "success")
    return redirect(request.referrer or url_for("tourist.dashboard"))


@tourist_bp.route("/track/<string:token>")
def family_track(token):
    """Privacy-gated Family Location Sharing page (read-only)."""
    profile = TouristProfile.query.filter_by(family_share_token=token).first()
    if not profile:
        return render_template("errors/404.html", reason="Family tracking link is invalid or expired.", code=404), 404
    tourist = profile.user
    sharing_active = bool(profile.family_share_enabled and tourist.location_sharing and tourist.has_location)
    return render_template(
        "tourist/family_track.html",
        profile=profile,
        tourist=tourist,
        sharing_active=sharing_active,
    )


@tourist_bp.route("/tourist/ai-suite")
@login_required
def ai_suite_page():
    history = (
        AIPrediction.query.filter_by(user_id=current_user.id)
        .order_by(AIPrediction.created_at.desc()).limit(12).all()
    )
    scores = (
        TouristSafetyScore.query.filter_by(user_id=current_user.id)
        .order_by(TouristSafetyScore.calculated_at.desc()).limit(10).all()
    )
    return render_template(
        "tourist/ai_suite.html",
        lat=current_user.last_latitude or 26.9124,
        lng=current_user.last_longitude or 75.7873,
        using_sample=not current_user.has_location,
        history=history,
        scores=scores,
    )


@tourist_bp.route("/tourist/offline-assist")
@login_required
def offline_assist():
    profile = current_user.ensure_tourist_profile()
    db.session.commit()
    contacts = EmergencyContact.query.filter_by(user_id=current_user.id).all()
    return render_template("tourist/offline_assist.html", profile=profile, contacts=contacts)


# --------------------------- Emergency contacts ---------------------------

@tourist_bp.route("/tourist/contacts")
@login_required
def contacts():
    if not current_user.is_tourist:
        return redirect(url_for("tourist.dashboard"))
    form = ContactForm()
    return render_template(
        "tourist/contacts.html",
        form=form,
        contacts=EmergencyContact.query.filter_by(user_id=current_user.id)
        .order_by(EmergencyContact.is_primary.desc(), EmergencyContact.name).all(),
    )


@tourist_bp.route("/tourist/contacts/add", methods=["POST"])
@login_required
def add_contact():
    if not current_user.is_tourist:
        return redirect(url_for("tourist.dashboard"))
    form = ContactForm()
    if form.validate_on_submit():
        if form.is_primary.data:
            for existing in current_user.emergency_contacts:
                existing.is_primary = False
        contact = EmergencyContact(
            user_id=current_user.id,
            name=form.name.data.strip(),
            phone=form.phone.data.strip(),
            relationship=form.relationship.data,
            is_primary=bool(form.is_primary.data),
            notify_by_email=bool(form.notify_by_email.data),
            email=form.email.data.strip().lower() if form.email.data else "",
        )
        db.session.add(contact)
        db.session.add(audit("contact_added", "emergency_contact", contact.name, "Emergency contact added"))
        db.session.commit()
        flash("Emergency contact added successfully.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("tourist.contacts"))


@tourist_bp.route("/tourist/contacts/<int:contact_id>/edit", methods=["GET", "POST"])
@login_required
def edit_contact(contact_id):
    contact = db.session.get(EmergencyContact, contact_id)
    if not contact or contact.user_id != current_user.id:
        flash("Contact not found.", "danger")
        return redirect(url_for("tourist.contacts"))
    form = ContactForm(obj=contact)
    if form.validate_on_submit():
        if form.is_primary.data:
            for existing in current_user.emergency_contacts:
                existing.is_primary = False
        contact.name = form.name.data.strip()
        contact.phone = form.phone.data.strip()
        contact.relationship = form.relationship.data
        contact.is_primary = bool(form.is_primary.data)
        contact.notify_by_email = bool(form.notify_by_email.data)
        contact.email = form.email.data.strip().lower() if form.email.data else ""
        db.session.add(audit("contact_updated", "emergency_contact", contact.id, "Emergency contact updated"))
        db.session.commit()
        flash("Contact updated.", "success")
        return redirect(url_for("tourist.contacts"))
    if request.method == "POST":
        flash_form_errors(form)
    return render_template("tourist/edit_contact.html", form=form, contact=contact)


@tourist_bp.route("/tourist/contacts/<int:contact_id>/delete", methods=["POST"])
@login_required
def delete_contact(contact_id):
    contact = db.session.get(EmergencyContact, contact_id)
    if not contact or contact.user_id != current_user.id:
        flash("Contact not found.", "danger")
        return redirect(url_for("tourist.contacts"))
    db.session.add(audit("contact_deleted", "emergency_contact", contact.id, "Emergency contact removed"))
    db.session.delete(contact)
    db.session.commit()
    flash("Contact removed.", "info")
    return redirect(url_for("tourist.contacts"))


# --------------------------- GPS / map -----------------------------------

@tourist_bp.route("/tourist/map")
@login_required
def live_map():
    form = LocationSharingForm(sharing=current_user.location_sharing)
    history = (
        LocationHistory.query.filter_by(user_id=current_user.id)
        .order_by(LocationHistory.recorded_at.desc()).limit(10).all()
    )
    geofences = (
        GeofenceEvent.query.filter_by(user_id=current_user.id)
        .order_by(GeofenceEvent.created_at.desc()).limit(6).all()
    )
    return render_template(
        "tourist/map.html",
        form=form,
        history=history,
        geofences=geofences,
        safe_zones=SafeZone.query.filter_by(is_active=True).count(),
        risk_zones=RiskZone.query.filter_by(is_active=True).count(),
    )


@tourist_bp.route("/tourist/location/consent", methods=["POST"])
@login_required
def location_consent():
    if not current_user.is_tourist:
        return jsonify({"error": "Only tourists can share location"}), 403
    enable = request.form.get("sharing") in ("y", "true", "1", "on")
    current_user.location_sharing = enable
    if not enable:
        current_user.last_latitude = None
        current_user.last_longitude = None
        current_user.last_location_accuracy = None
        current_user.last_location_at = None
        socketio.emit("location_stopped", {"user_id": current_user.id}, to="admins")
    db.session.add(audit(
        "location_consent_enabled" if enable else "location_consent_disabled",
        "user", current_user.id, "Explicit location sharing consent updated",
    ))
    db.session.commit()
    flash("Live location sharing is now ON." if enable else "Live location sharing is now OFF.", "info")
    return redirect(url_for("tourist.live_map"))


@tourist_bp.route("/api/location/update", methods=["POST"])
@api_auth_required(Role.TOURIST.value)
def api_location_update():
    """Accept a GPS fix only when the tourist has explicitly enabled sharing, and run geofence checks."""
    if not current_user.location_sharing:
        return jsonify({"error": "Enable location sharing consent first"}), 403
    data = request.get_json(silent=True) or {}
    lat, lng = data.get("latitude"), data.get("longitude")
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Invalid GPS coordinates"}), 400
    accuracy = data.get("accuracy")
    try:
        accuracy = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        accuracy = None
    lat_f, lng_f = float(lat), float(lng)
    current_user.last_latitude = lat_f
    current_user.last_longitude = lng_f
    current_user.last_location_accuracy = accuracy
    current_user.last_location_at = utcnow()
    db.session.add(LocationHistory(
        user_id=current_user.id, latitude=lat_f, longitude=lng_f,
        accuracy=accuracy, source=str(data.get("source", "gps"))[:20],
    ))
    geofence_alerts = _evaluate_geofences(current_user, lat_f, lng_f)
    db.session.add(audit("location_shared", "user", current_user.id, "GPS position shared with consent"))
    db.session.commit()
    socketio.emit("location_update", {
        "user_id": current_user.id, "name": current_user.display_name,
        "lat": lat_f, "lng": lng_f, "accuracy": accuracy,
        "updated_at": current_user.last_location_at.isoformat(),
    }, to="admins")
    return jsonify({
        "message": "Location updated",
        "latitude": lat_f,
        "longitude": lng_f,
        "accuracy": accuracy,
        "geofence_alerts": geofence_alerts,
        "updated_at": current_user.last_location_at.isoformat(),
    })


@tourist_bp.route("/tourist/risk")
@login_required
def risk_page():
    return render_template(
        "tourist/risk.html",
        lat=current_user.last_latitude or 26.9124,
        lng=current_user.last_longitude or 75.7873,
        using_sample=not current_user.has_location,
    )


@tourist_bp.route("/tourist/notifications")
@login_required
def notifications_page():
    notes = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc()).limit(50).all()
    )
    return render_template("tourist/notifications.html", notifications=notes)


@tourist_bp.route("/api/notifications/fcm-token", methods=["POST"])
@api_auth_required()
def api_save_fcm_token():
    data = request.get_json(silent=True) or {}
    token = (data.get("token") or "").strip()[:255]
    if not token:
        return jsonify({"error": "FCM token is required"}), 400
    current_user.fcm_token = token
    db.session.add(audit("fcm_token_registered", "user", current_user.id, "Push notification device registered"))
    db.session.commit()
    return jsonify({"message": "Device push token saved"})


@tourist_bp.route("/api/notifications/mark-read", methods=["POST"])
@api_auth_required()
def api_mark_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify({"message": "Notifications marked as read"})
