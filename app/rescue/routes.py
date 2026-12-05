"""Rescue team dashboard, accept/reject workflow, live navigation and incident response."""
from __future__ import annotations

import json

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..ai_engine.suite import recommend_safe_route
from ..extensions import db, socketio
from ..models import EmergencyEvidence, RescueAssignment, RescueTeam, Role, SOSAlert, SOSStatus, utcnow
from ..notifications.service import broadcast_admin_event, create_in_app_notification, notify_status_change
from ..security import api_auth_required
from ..utils import audit, flash_form_errors, haversine_km, valid_coordinates
from .forms import RescueUpdateForm

rescue_bp = Blueprint("rescue", __name__)


@rescue_bp.before_request
@login_required
def require_rescue():
    if not current_user.is_rescue:
        abort(403)


def _team() -> RescueTeam | None:
    if current_user.team_id:
        return db.session.get(RescueTeam, current_user.team_id)
    return RescueTeam.query.filter_by(email=current_user.email).first()


@rescue_bp.route("/rescue/dashboard")
def dashboard():
    team = _team()
    alerts = []
    assignments = {}
    if team:
        alerts = (
            SOSAlert.query.filter_by(rescue_team_id=team.id)
            .filter(SOSAlert.status != SOSStatus.RESOLVED.value)
            .order_by(SOSAlert.reported_at.desc()).all()
        )
        for a in alerts:
            assignments[a.id] = (
                RescueAssignment.query.filter_by(sos_alert_id=a.id, rescue_team_id=team.id)
                .order_by(RescueAssignment.created_at.desc())
                .first()
            )
    resolved = SOSAlert.query.filter_by(
        rescue_team_id=team.id if team else -1, status=SOSStatus.RESOLVED.value
    ).count()
    return render_template(
        "rescue/dashboard.html",
        team=team,
        alerts=alerts,
        assignments=assignments,
        resolved_count=resolved,
        form=RescueUpdateForm(),
    )


@rescue_bp.route("/rescue/incidents/<int:alert_id>")
def incident_detail(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    team = _team()
    if not alert or not team or alert.rescue_team_id != team.id:
        abort(403)
    assignment = (
        RescueAssignment.query.filter_by(sos_alert_id=alert.id, rescue_team_id=team.id)
        .order_by(RescueAssignment.created_at.desc())
        .first()
    )
    t_lat = team.current_latitude if team.current_latitude is not None else team.latitude
    t_lng = team.current_longitude if team.current_longitude is not None else team.longitude
    nav_route = None
    if t_lat is not None and t_lng is not None:
        try:
            nav_route = recommend_safe_route(t_lat, t_lng, alert.latitude, alert.longitude, persist=False)
        except Exception:
            nav_route = None

    evidence = EmergencyEvidence.query.filter_by(sos_alert_id=alert.id).order_by(EmergencyEvidence.created_at.desc()).all()
    parsed_evidence = []
    for ev in evidence:
        ai_info = {}
        try:
            ai_info = json.loads(ev.ai_accident_analysis_json or "{}")
        except Exception:
            pass
        parsed_evidence.append({"item": ev, "ai": ai_info})

    return render_template(
        "rescue/incident_detail.html",
        alert=alert,
        team=team,
        assignment=assignment,
        nav_route=nav_route,
        evidence_list=parsed_evidence,
        form=RescueUpdateForm(),
        activity=[a for a in alert.notifications if a.channel == "in_app"],
    )


@rescue_bp.route("/rescue/incidents/<int:alert_id>/respond", methods=["POST"])
def respond_assignment(alert_id):
    """Accept or reject an assigned incident."""
    alert = db.session.get(SOSAlert, alert_id)
    team = _team()
    if not alert or not team or alert.rescue_team_id != team.id:
        abort(403)
    decision = (request.form.get("decision") or "").strip().lower()
    reason = (request.form.get("reason") or "").strip()[:500]
    assignment = (
        RescueAssignment.query.filter_by(sos_alert_id=alert.id, rescue_team_id=team.id)
        .order_by(RescueAssignment.created_at.desc())
        .first()
    )
    if not assignment:
        assignment = RescueAssignment(
            sos_alert_id=alert.id, rescue_team_id=team.id, assigned_by_id=alert.assigned_by_id
        )
        db.session.add(assignment)

    if decision == "accept":
        assignment.status = "Accepted"
        assignment.accepted_at = utcnow()
        team.availability = "Busy"
        if alert.status in (SOSStatus.PENDING.value, SOSStatus.ACKNOWLEDGED.value, SOSStatus.ASSIGNED.value):
            alert.status = SOSStatus.IN_PROGRESS.value
        db.session.add(audit("rescue_assignment_accepted", "sos_alert", alert.incident_id, f"Accepted by {team.team_code}"))
        notify_status_change(alert, alert.status)
        db.session.commit()
        flash(f"Assignment {alert.incident_id} accepted. Safe navigation is active.", "success")
        return redirect(url_for("rescue.incident_detail", alert_id=alert.id))

    if decision == "reject":
        assignment.status = "Rejected"
        assignment.rejection_reason = reason or "Team unavailable"
        alert.rescue_team_id = None
        alert.status = SOSStatus.ACKNOWLEDGED.value
        team.availability = "Available"
        db.session.add(audit(
            "rescue_assignment_rejected",
            "sos_alert",
            alert.incident_id,
            f"Rejected by {team.team_code}: {assignment.rejection_reason}",
        ))
        from ..models import User

        for adm in User.query.filter_by(role=Role.ADMIN.value, is_active=True).all():
            create_in_app_notification(
                adm.id,
                f"Assignment Rejected: {alert.incident_id}",
                f"{team.name} declined {alert.incident_id} ({assignment.rejection_reason}). Reassign immediately.",
                alert.id,
            )
        broadcast_admin_event("assignment_rejected", {
            "incident_id": alert.incident_id, "alert_id": alert.id, "team": team.name, "reason": assignment.rejection_reason,
        })
        db.session.commit()
        flash(f"Assignment {alert.incident_id} declined and returned to Admin dispatch.", "warning")
        return redirect(url_for("rescue.dashboard"))

    flash("Invalid assignment response.", "danger")
    return redirect(url_for("rescue.incident_detail", alert_id=alert.id))


@rescue_bp.route("/rescue/incidents/<int:alert_id>/update", methods=["POST"])
def update_incident(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    team = _team()
    if not alert or not team or alert.rescue_team_id != team.id:
        abort(403)
    form = RescueUpdateForm()
    if form.validate_on_submit():
        target = form.status.data
        if target == SOSStatus.RESOLVED.value and alert.status != SOSStatus.IN_PROGRESS.value:
            flash("Mark the incident as In Progress before resolving it.", "warning")
            return redirect(url_for("rescue.incident_detail", alert_id=alert.id))
        alert.status = target
        if form.notes.data:
            note = form.notes.data.strip()
            alert.resolution_notes = (alert.resolution_notes + "\n" + note).strip() if alert.resolution_notes else note
        if target == SOSStatus.IN_PROGRESS.value and not alert.acknowledged_at:
            alert.acknowledged_at = utcnow()
        if target == SOSStatus.RESOLVED.value:
            alert.resolved_at = utcnow()
            team.availability = "Available"

        assignment = (
            RescueAssignment.query.filter_by(sos_alert_id=alert.id, rescue_team_id=team.id)
            .order_by(RescueAssignment.created_at.desc())
            .first()
        )
        if assignment:
            stage = form.stage.data if hasattr(form, "stage") else "En Route"
            if target == SOSStatus.RESOLVED.value:
                assignment.status = "Completed"
                assignment.completed_at = utcnow()
            elif stage == "On Scene":
                assignment.status = "On Scene"
                assignment.arrived_at = assignment.arrived_at or utcnow()
            else:
                assignment.status = "En Route"
                assignment.accepted_at = assignment.accepted_at or utcnow()
            if form.notes.data:
                assignment.notes = form.notes.data.strip()

        db.session.add(audit("rescue_status_updated", "sos_alert", alert.incident_id, f"Rescue status -> {target}"))
        notify_status_change(alert, target)
        db.session.commit()
        socketio.emit("incident_update", {
            "incident_id": alert.incident_id, "status": target, "team": team.name,
        }, to="admins")
        flash(f"Incident {alert.incident_id} updated to {target}.", "success")
        return redirect(url_for("rescue.dashboard"))
    flash_form_errors(form)
    return redirect(url_for("rescue.incident_detail", alert_id=alert.id))


@rescue_bp.route("/api/rescue/location", methods=["POST"])
@api_auth_required(Role.RESCUE.value)
def api_update_rescue_location():
    """Allow active rescue team to stream live GPS position to admins & assigned tourist."""
    team = _team()
    if not team:
        return jsonify({"error": "No rescue team linked to this account."}), 400
    data = request.get_json(silent=True) or {}
    lat, lng = data.get("latitude"), data.get("longitude")
    if not valid_coordinates(lat, lng):
        return jsonify({"error": "Valid coordinates are required."}), 400
    lat_f, lng_f = float(lat), float(lng)
    team.current_latitude = lat_f
    team.current_longitude = lng_f
    team.last_location_at = utcnow()

    active_alerts = (
        SOSAlert.query.filter_by(rescue_team_id=team.id)
        .filter(SOSAlert.status != SOSStatus.RESOLVED.value)
        .all()
    )
    for alert in active_alerts:
        dist = round(haversine_km(lat_f, lng_f, alert.latitude, alert.longitude), 2)
        eta = max(2, round(dist * 3))
        assignment = (
            RescueAssignment.query.filter_by(sos_alert_id=alert.id, rescue_team_id=team.id)
            .order_by(RescueAssignment.created_at.desc())
            .first()
        )
        if assignment:
            assignment.team_latitude = lat_f
            assignment.team_longitude = lng_f
            assignment.distance_km = dist
            assignment.eta_minutes = eta
        socketio.emit("rescue_location_update", {
            "alert_id": alert.id,
            "incident_id": alert.incident_id,
            "team_name": team.name,
            "lat": lat_f,
            "lng": lng_f,
            "distance_km": dist,
            "eta_minutes": eta,
        }, to=f"user_{alert.user_id}")

    socketio.emit("rescue_team_moved", {
        "team_id": team.id, "team_code": team.team_code, "name": team.name, "lat": lat_f, "lng": lng_f,
    }, to="admins")
    db.session.commit()
    return jsonify({"message": "Rescue team location updated", "lat": lat_f, "lng": lng_f})
