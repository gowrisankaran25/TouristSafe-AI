"""Administrator routes: monitoring, zone management, teams, incidents, analytics."""
from __future__ import annotations

import csv
import io
import json
from collections import Counter
from datetime import timedelta

from flask import Blueprint, Response, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from ..ai_engine.predictor import clear_model_cache, train_model
from ..emergency.routes import evaluate_escalations
from ..extensions import db, socketio
from ..models import (
    AIPrediction, AuditLog, EmergencyEvidence, GeofenceEvent, IncidentReport, LocationHistory,
    Notification, RescueAssignment, RescueTeam, RiskZone, Role, SafeZone, SOSAlert, SOSStatus,
    User, utcnow,
)
from ..notifications.service import broadcast_rescue_event, delivery_stats, notify_status_change, retry_failed_notifications
from ..qr_utils import generate_qr_svg
from ..utils import audit, flash_form_errors, haversine_km
from .forms import AssignTeamForm, EditTeamForm, ReportForm, RescueTeamForm, StatusForm, ZoneForm

admin_bp = Blueprint("admin", __name__)


@admin_bp.before_request
@login_required
def require_admin():
    if not current_user.is_admin:
        abort(403)


# ------------------------------- Dashboard -------------------------------

@admin_bp.route("/admin/dashboard")
def dashboard():
    try:
        evaluate_escalations()
    except Exception:
        pass
    active = SOSAlert.query.filter(SOSAlert.status != SOSStatus.RESOLVED.value).order_by(SOSAlert.reported_at.desc()).all()
    cutoff = utcnow() - timedelta(minutes=10)
    active_cutoff = utcnow() - timedelta(hours=24)
    live_tourists = User.query.filter(
        User.role == Role.TOURIST.value,
        User.location_sharing.is_(True),
        User.last_location_at >= cutoff,
        User.last_latitude.isnot(None),
    ).all()
    active_tourists_count = User.query.filter(
        User.role == Role.TOURIST.value,
        User.is_active.is_(True),
        (User.location_sharing.is_(True) | (User.last_location_at >= active_cutoff)),
    ).count()
    stats = {
        "tourists": User.query.filter_by(role=Role.TOURIST.value).count(),
        "active_tourists": active_tourists_count,
        "alerts": SOSAlert.query.count(),
        "active": len(active),
        "pending": sum(1 for a in active if a.status == SOSStatus.PENDING.value),
        "escalated": sum(1 for a in active if a.escalated),
        "resolved": SOSAlert.query.filter_by(status=SOSStatus.RESOLVED.value).count(),
        "teams": RescueTeam.query.count(),
        "available_teams": RescueTeam.query.filter_by(availability="Available").count(),
        "active_teams": RescueTeam.query.filter(RescueTeam.availability.in_(["Available", "Busy"])).count(),
        "high_risk_zones": RiskZone.query.filter_by(risk_level="High", is_active=True).count(),
    }
    notif_stats = delivery_stats()
    recent = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(12).all()
    recent_geofences = GeofenceEvent.query.order_by(GeofenceEvent.created_at.desc()).limit(6).all()
    high_risk_zones = RiskZone.query.filter_by(risk_level="High", is_active=True).order_by(RiskZone.incident_count.desc()).limit(5).all()
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        notif_stats=notif_stats,
        active_alerts=active,
        live_tourists=live_tourists,
        recent_activity=recent,
        recent_geofences=recent_geofences,
        high_risk_zones=high_risk_zones,
    )


# ------------------------------- Tourists --------------------------------

@admin_bp.route("/admin/tourists")
def tourists():
    q = request.args.get("q", "").strip()
    query = User.query.filter_by(role=Role.TOURIST.value)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            User.full_name.ilike(like), User.username.ilike(like),
            User.email.ilike(like), User.phone.ilike(like),
        ))
    pagination = query.order_by(User.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=20, error_out=False
    )
    return render_template(
        "admin/tourists.html", tourists=pagination.items, pagination=pagination, q=q,
    )


@admin_bp.route("/admin/tourists/<int:user_id>")
def tourist_detail(user_id):
    user = db.session.get(User, user_id)
    if not user or not user.is_tourist:
        flash("Tourist not found.", "danger")
        return redirect(url_for("admin.tourists"))
    history = (
        LocationHistory.query.filter_by(user_id=user.id)
        .order_by(LocationHistory.recorded_at.desc()).limit(20).all()
    )
    alerts = (
        SOSAlert.query.filter_by(user_id=user.id)
        .order_by(SOSAlert.reported_at.desc()).all()
    )
    return render_template("admin/tourist_detail.html", tourist=user, history=history, alerts=alerts)


# ------------------------------ Incidents --------------------------------

@admin_bp.route("/admin/incidents")
def incidents():
    status_filter = request.args.get("status", "").strip()
    severity_filter = request.args.get("severity", "").strip()
    q = request.args.get("q", "").strip()
    query = SOSAlert.query
    if status_filter in SOSStatus.choices():
        query = query.filter_by(status=status_filter)
    if severity_filter in {"Critical", "High", "Medium", "Low"}:
        query = query.filter_by(severity_level=severity_filter)
    if q:
        like = f"%{q}%"
        query = query.outerjoin(User, SOSAlert.user_id == User.id).filter(or_(
            SOSAlert.incident_id.ilike(like),
            SOSAlert.emergency_category.ilike(like),
            SOSAlert.description.ilike(like),
            User.full_name.ilike(like),
            User.username.ilike(like),
        ))
    pagination = query.order_by(SOSAlert.reported_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=20, error_out=False
    )
    return render_template(
        "admin/incidents.html", alerts=pagination.items, pagination=pagination,
        statuses=SOSStatus.choices(), status_filter=status_filter,
        severity_filter=severity_filter, q=q,
        teams=RescueTeam.query.order_by(RescueTeam.name).all(),
    )


@admin_bp.route("/admin/incidents/<int:alert_id>")
def incident_detail(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        flash("Incident not found.", "danger")
        return redirect(url_for("admin.incidents"))
    assign_form = AssignTeamForm()
    teams = RescueTeam.query.all()
    has_alert_location = alert.latitude is not None and alert.longitude is not None
    teams_with_distance = []
    for team in teams:
        distance = None
        if has_alert_location and team.current_latitude is not None and team.current_longitude is not None:
            distance = haversine_km(alert.latitude, alert.longitude, team.current_latitude, team.current_longitude)
        teams_with_distance.append((team, distance))
    teams_with_distance.sort(key=lambda item: (
        item[1] if item[1] is not None else float("inf"), item[0].name
    ))
    assign_form.rescue_team_id.choices = [
        (team.id, (
            f"{team.team_code} — {team.name} ({team.availability})"
            + (f" · {distance:.1f} km away" if distance is not None else " · location unknown")
        ))
        for team, distance in teams_with_distance
    ]
    status_form = StatusForm(obj=alert)
    report = IncidentReport.query.filter_by(sos_alert_id=alert.id).order_by(IncidentReport.created_at.desc()).first()
    report_form = ReportForm(obj=report) if report else ReportForm(
        title=f"Incident report {alert.incident_id}",
        summary=f"Emergency alert raised by {alert.tourist.display_name} at {alert.reported_at.isoformat()} UTC.",
    )
    activity = AuditLog.query.filter_by(entity_type="sos_alert", entity_id=alert.incident_id).order_by(AuditLog.created_at).all()
    return render_template(
        "admin/incident_detail.html", alert=alert, assign_form=assign_form,
        status_form=status_form, report_form=report_form, report=report, activity=activity,
        notifications=alert.notifications,
    )


@admin_bp.route("/admin/incidents/<int:alert_id>/acknowledge", methods=["POST"])
def acknowledge_incident(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        abort(404)
    if alert.can_transition_to(SOSStatus.ACKNOWLEDGED.value):
        alert.status = SOSStatus.ACKNOWLEDGED.value
        alert.acknowledged_at = utcnow()
        db.session.add(audit("sos_acknowledged", "sos_alert", alert.incident_id, "Acknowledged by administrator"))
        notify_status_change(alert, alert.status)
        db.session.commit()
        flash(f"Incident {alert.incident_id} acknowledged.", "success")
    else:
        flash("This incident has already progressed beyond acknowledgement.", "warning")
    return redirect(url_for("admin.incident_detail", alert_id=alert.id))


@admin_bp.route("/admin/incidents/<int:alert_id>/assign", methods=["POST"])
def assign_incident(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        abort(404)
    form = AssignTeamForm()
    form.rescue_team_id.choices = [(t.id, t.name) for t in RescueTeam.query.all()]
    if form.validate_on_submit():
        team = db.session.get(RescueTeam, form.rescue_team_id.data)
        if not team or team.availability == "Offline":
            flash("Select an available rescue team.", "warning")
            return redirect(url_for("admin.incident_detail", alert_id=alert.id))
        alert.rescue_team_id = team.id
        alert.assigned_by_id = current_user.id
        alert.status = SOSStatus.ASSIGNED.value
        alert.assigned_at = utcnow()
        team.availability = "Busy"
        t_lat = team.current_latitude if team.current_latitude is not None else team.latitude
        t_lng = team.current_longitude if team.current_longitude is not None else team.longitude
        dist_km = round(haversine_km(t_lat, t_lng, alert.latitude, alert.longitude), 2) if (t_lat and t_lng) else None
        eta_min = max(2, round(dist_km * 3)) if dist_km is not None else None
        db.session.add(RescueAssignment(
            sos_alert_id=alert.id,
            rescue_team_id=team.id,
            assigned_by_id=current_user.id,
            status="Offered",
            distance_km=dist_km,
            eta_minutes=eta_min,
            team_latitude=t_lat,
            team_longitude=t_lng,
        ))
        db.session.add(audit("sos_assigned", "sos_alert", alert.incident_id, f"Assigned to {team.team_code}"))
        notify_status_change(alert, alert.status)
        db.session.commit()
        socketio.emit("incident_update", {
            "incident_id": alert.incident_id, "status": alert.status, "team": team.name,
        }, to="admins")
        broadcast_rescue_event("rescue_assigned", {
            "incident_id": alert.incident_id, "alert_id": alert.id, "team_id": team.id,
        })
        flash(f"Incident assigned to {team.name}.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("admin.incident_detail", alert_id=alert.id))


@admin_bp.route("/admin/incidents/<int:alert_id>/status", methods=["POST"])
def update_incident_status(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        abort(404)
    form = StatusForm()
    if form.validate_on_submit():
        target = form.status.data
        if target == SOSStatus.RESOLVED.value and not alert.rescue_team_id:
            flash("Assign a rescue team before resolving an incident.", "warning")
            return redirect(url_for("admin.incident_detail", alert_id=alert.id))
        if not alert.can_transition_to(target):
            flash("Invalid status transition (statuses can only move forward).", "warning")
            return redirect(url_for("admin.incident_detail", alert_id=alert.id))
        alert.status = target
        if form.resolution_notes.data:
            alert.resolution_notes = form.resolution_notes.data.strip()
        if target == SOSStatus.ACKNOWLEDGED.value and not alert.acknowledged_at:
            alert.acknowledged_at = utcnow()
        if target == SOSStatus.RESOLVED.value:
            alert.resolved_at = utcnow()
            if alert.rescue_team:
                alert.rescue_team.availability = "Available"
        db.session.add(audit("sos_status_changed", "sos_alert", alert.incident_id, f"Status -> {target}"))
        notify_status_change(alert, target)
        db.session.commit()
        socketio.emit("incident_update", {"incident_id": alert.incident_id, "status": target}, to="admins")
        flash(f"Status updated to {target}.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("admin.incident_detail", alert_id=alert.id))


@admin_bp.route("/admin/incidents/<int:alert_id>/report", methods=["POST"])
def save_incident_report(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        abort(404)
    form = ReportForm()
    if form.validate_on_submit():
        report = IncidentReport.query.filter_by(sos_alert_id=alert.id).order_by(IncidentReport.created_at.desc()).first()
        if not report:
            report = IncidentReport(
                sos_alert_id=alert.id, created_by_id=current_user.id,
                report_code=IncidentReport.generate_report_code(),
            )
            db.session.add(report)
        report.title = form.title.data.strip()
        report.summary = form.summary.data.strip()
        report.findings = form.findings.data.strip()
        report.status = form.status.data
        db.session.add(audit("report_saved", "incident_report", report.report_code, "Incident report saved"))
        db.session.commit()
        flash(f"Report {report.report_code} saved.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("admin.incident_detail", alert_id=alert.id))


@admin_bp.route("/admin/incidents/<int:alert_id>/report/print")
def print_report(alert_id):
    alert = db.session.get(SOSAlert, alert_id)
    if not alert:
        abort(404)
    report = IncidentReport.query.filter_by(sos_alert_id=alert.id).order_by(IncidentReport.created_at.desc()).first()
    if not report:
        flash("Create a report before printing.", "warning")
        return redirect(url_for("admin.incident_detail", alert_id=alert.id))
    return render_template("admin/report_print.html", alert=alert, report=report)


# -------------------------------- Zones ----------------------------------

def _zone_model(kind):
    if kind == "safe":
        return SafeZone
    if kind == "risk":
        return RiskZone
    abort(404)


@admin_bp.route("/admin/zones")
def zones():
    return render_template(
        "admin/zones.html",
        safe_zones=SafeZone.query.order_by(SafeZone.name).all(),
        risk_zones=RiskZone.query.order_by(RiskZone.name).all(),
    )


@admin_bp.route("/admin/zones/<string:kind>/new", methods=["GET", "POST"])
def zone_new(kind):
    model = _zone_model(kind)
    form = ZoneForm()
    if form.validate_on_submit():
        common = dict(
            name=form.name.data.strip(), description=(form.description.data or "").strip(),
            latitude=form.latitude.data, longitude=form.longitude.data,
            radius_m=form.radius_m.data, address=(form.address.data or "").strip(),
            source=(form.source.data or "Administrator entry").strip(),
            verified_on=form.verified_on.data, is_active=bool(form.is_active.data),
        )
        if kind == "safe":
            zone = SafeZone(
                **common, category=(form.category.data or "general").strip().lower(),
                contact_phone=(form.contact_phone.data or "").strip(),
                opening_hours=(form.opening_hours.data or "").strip(),
                created_by_id=current_user.id,
            )
        else:
            zone = RiskZone(
                **common, risk_level=form.risk_level.data,
                incident_count=form.incident_count.data or 0,
                advice=(form.advice.data or "").strip() or "Stay alert and avoid isolated areas.",
                is_restricted=bool(form.is_restricted.data),
            )
        db.session.add(zone)
        db.session.add(audit("zone_created", kind + "_zone", zone.name, "Zone created by administrator"))
        db.session.commit()
        flash(f"{kind.title()} zone created.", "success")
        return redirect(url_for("admin.zones"))
    if request.method == "POST":
        flash_form_errors(form)
    return render_template("admin/zone_form.html", form=form, kind=kind, zone=None)


@admin_bp.route("/admin/zones/<string:kind>/<int:zone_id>/edit", methods=["GET", "POST"])
def zone_edit(kind, zone_id):
    model = _zone_model(kind)
    zone = db.session.get(model, zone_id)
    if not zone:
        abort(404)
    form = ZoneForm(obj=zone)
    if request.method == "GET":
        form.category.data = getattr(zone, "category", "")
        form.contact_phone.data = getattr(zone, "contact_phone", "")
        form.opening_hours.data = getattr(zone, "opening_hours", "")
        form.risk_level.data = getattr(zone, "risk_level", "Medium")
        form.incident_count.data = getattr(zone, "incident_count", 0)
        form.advice.data = getattr(zone, "advice", "")
        form.is_restricted.data = getattr(zone, "is_restricted", False)
    if form.validate_on_submit():
        zone.name = form.name.data.strip()
        zone.description = (form.description.data or "").strip()
        zone.latitude = form.latitude.data
        zone.longitude = form.longitude.data
        zone.radius_m = form.radius_m.data
        zone.address = (form.address.data or "").strip()
        zone.source = (form.source.data or "Administrator entry").strip()
        zone.verified_on = form.verified_on.data
        zone.is_active = bool(form.is_active.data)
        if kind == "safe":
            zone.category = (form.category.data or "general").strip().lower()
            zone.contact_phone = (form.contact_phone.data or "").strip()
            zone.opening_hours = (form.opening_hours.data or "").strip()
        else:
            zone.risk_level = form.risk_level.data
            zone.incident_count = form.incident_count.data or 0
            zone.advice = (form.advice.data or "").strip()
            zone.is_restricted = bool(form.is_restricted.data)
        db.session.add(audit("zone_updated", kind + "_zone", zone.id, "Zone updated"))
        db.session.commit()
        flash("Zone updated.", "success")
        return redirect(url_for("admin.zones"))
    if request.method == "POST":
        flash_form_errors(form)
    return render_template("admin/zone_form.html", form=form, kind=kind, zone=zone)


@admin_bp.route("/admin/zones/<string:kind>/<int:zone_id>/delete", methods=["POST"])
def zone_delete(kind, zone_id):
    model = _zone_model(kind)
    zone = db.session.get(model, zone_id)
    if not zone:
        abort(404)
    db.session.add(audit("zone_deleted", kind + "_zone", zone.id, "Zone deleted"))
    db.session.delete(zone)
    db.session.commit()
    flash("Zone deleted.", "info")
    return redirect(url_for("admin.zones"))


# ----------------------------- Rescue teams ------------------------------

@admin_bp.route("/admin/teams")
def teams():
    return render_template("admin/teams.html", teams=RescueTeam.query.order_by(RescueTeam.name).all())


@admin_bp.route("/admin/teams/new", methods=["GET", "POST"])
def team_new():
    form = RescueTeamForm()
    if form.validate_on_submit():
        if RescueTeam.query.filter_by(team_code=form.team_code.data.strip().upper()).first():
            flash("That team code is already in use.", "danger")
            return render_template("admin/team_form.html", form=form, team=None)
        team = RescueTeam(
            name=form.name.data.strip(), team_code=form.team_code.data.strip().upper(),
            phone=form.phone.data.strip(), email=form.email.data.strip().lower(),
            base_location=(form.base_location.data or "").strip(),
            latitude=form.latitude.data, longitude=form.longitude.data,
            members_count=form.members_count.data or 2, availability=form.availability.data,
            notes=(form.notes.data or "").strip(),
        )
        db.session.add(team)
        db.session.flush()
        member = User(
            username=form.username.data.strip().lower(),
            email=form.email.data.strip().lower(),
            full_name=form.name.data.strip(), phone=form.phone.data.strip(),
            role=Role.RESCUE.value, team_id=team.id,
        )
        member.set_password(form.password.data)
        db.session.add(member)
        db.session.add(audit("team_created", "rescue_team", team.team_code, "Rescue team and login created"))
        db.session.commit()
        flash(f"Rescue team {team.name} created with login {member.username}.", "success")
        return redirect(url_for("admin.teams"))
    if request.method == "POST":
        flash_form_errors(form)
    return render_template("admin/team_form.html", form=form, team=None)


@admin_bp.route("/admin/teams/<int:team_id>/edit", methods=["GET", "POST"])
def team_edit(team_id):
    team = db.session.get(RescueTeam, team_id)
    if not team:
        abort(404)
    form = EditTeamForm(obj=team)
    if form.validate_on_submit():
        duplicate = RescueTeam.query.filter(
            RescueTeam.team_code == form.team_code.data.strip().upper(), RescueTeam.id != team.id
        ).first()
        if duplicate:
            flash("That team code is already in use.", "danger")
            return render_template("admin/team_form.html", form=form, team=team)
        team.name = form.name.data.strip()
        team.team_code = form.team_code.data.strip().upper()
        team.phone = form.phone.data.strip()
        team.base_location = (form.base_location.data or "").strip()
        team.latitude = form.latitude.data
        team.longitude = form.longitude.data
        team.members_count = form.members_count.data or 2
        team.availability = form.availability.data
        team.notes = (form.notes.data or "").strip()
        db.session.add(audit("team_updated", "rescue_team", team.id, "Rescue team updated"))
        db.session.commit()
        flash("Rescue team updated.", "success")
        return redirect(url_for("admin.teams"))
    if request.method == "POST":
        flash_form_errors(form)
    return render_template("admin/team_form.html", form=form, team=team)


@admin_bp.route("/admin/teams/<int:team_id>/availability", methods=["POST"])
def team_availability(team_id):
    team = db.session.get(RescueTeam, team_id)
    if not team:
        abort(404)
    value = request.form.get("availability")
    if value in ("Available", "Busy", "Offline"):
        team.availability = value
        db.session.add(audit("team_availability", "rescue_team", team.id, f"Availability -> {value}"))
        db.session.commit()
        flash(f"{team.name} marked {value.lower()}.", "info")
    return redirect(url_for("admin.teams"))


# ------------------------------- Analytics -------------------------------

@admin_bp.route("/admin/analytics")
def analytics():
    # Load only the columns needed for charts instead of full alert objects.
    alert_rows = db.session.query(
        SOSAlert.reported_at, SOSAlert.acknowledged_at, SOSAlert.status,
        SOSAlert.risk_category_at_alert, SOSAlert.emergency_category,
        SOSAlert.latitude, SOSAlert.longitude, SOSAlert.rescue_team_id,
        SOSAlert.assigned_at, SOSAlert.resolved_at,
    ).all()
    months, monthly = [], []
    now = utcnow()
    for offset in range(5, -1, -1):
        month = (now.replace(day=1) - timedelta(days=offset * 30)).replace(day=1)
        key = month.strftime("%Y-%m")
        months.append(month.strftime("%b %Y"))
        monthly.append(sum(1 for a in alert_rows if a.reported_at.strftime("%Y-%m") == key))

    yearly_counts = Counter(a.reported_at.strftime("%Y") for a in alert_rows)
    years = sorted(yearly_counts.keys()) or [now.strftime("%Y")]
    yearly = [yearly_counts.get(y, 0) for y in years]

    status_counts = dict(
        db.session.query(SOSAlert.status, func.count(SOSAlert.id)).group_by(SOSAlert.status).all()
    )
    risk_counts = dict(
        db.session.query(SOSAlert.risk_category_at_alert, func.count(SOSAlert.id))
        .group_by(SOSAlert.risk_category_at_alert).all()
    )
    category_counts = dict(
        db.session.query(SOSAlert.emergency_category, func.count(SOSAlert.id))
        .group_by(SOSAlert.emergency_category).all()
    )
    hotspots = Counter(
        (round(a.latitude, 2), round(a.longitude, 2)) for a in alert_rows
    ).most_common(5)
    high_risk_zones = RiskZone.query.filter_by(risk_level="High", is_active=True).all()

    # AI Prediction Analytics
    predictions = AIPrediction.query.order_by(AIPrediction.created_at.desc()).limit(500).all()
    ai_type_counts = Counter(p.prediction_type for p in predictions)
    ai_origin_counts = Counter(p.data_origin for p in predictions)

    # Rescue Team Performance
    teams = RescueTeam.query.order_by(RescueTeam.name).all()
    team_perf = []
    for t in teams:
        t_alerts = [a for a in alert_rows if a.rescue_team_id == t.id]
        t_resolved = [a for a in t_alerts if a.status == SOSStatus.RESOLVED.value]
        res_mins = [
            (a.resolved_at - a.assigned_at).total_seconds() / 60.0
            for a in t_resolved if a.resolved_at and a.assigned_at
        ]
        rejected_cnt = RescueAssignment.query.filter_by(rescue_team_id=t.id, status="Rejected").count()
        team_perf.append({
            "team": t,
            "total_assigned": len(t_alerts),
            "resolved": len(t_resolved),
            "rejected": rejected_cnt,
            "avg_resolution_min": round(sum(res_mins) / len(res_mins), 1) if res_mins else 0,
        })

    notif_stats = delivery_stats()
    resolved_count = status_counts.get(SOSStatus.RESOLVED.value, 0)
    total_alerts = sum(status_counts.values())
    stats = {
        "tourists": User.query.filter_by(role=Role.TOURIST.value).count(),
        "alerts": total_alerts,
        "active": total_alerts - resolved_count,
        "resolved": resolved_count,
        "reports": IncidentReport.query.count(),
        "avg_response_minutes": _average_response(alert_rows),
        "ai_predictions": AIPrediction.query.count(),
    }
    return render_template(
        "admin/analytics.html",
        stats=stats,
        months=months,
        monthly=monthly,
        years=years,
        yearly=yearly,
        status_labels=list(status_counts.keys()),
        status_values=list(status_counts.values()),
        risk_labels=list(risk_counts.keys()),
        risk_values=list(risk_counts.values()),
        category_labels=list(category_counts.keys()),
        category_values=list(category_counts.values()),
        ai_type_labels=list(ai_type_counts.keys()),
        ai_type_values=list(ai_type_counts.values()),
        ai_origin_counts=dict(ai_origin_counts),
        team_perf=team_perf,
        notif_stats=notif_stats,
        hotspots=hotspots,
        high_risk_zones=high_risk_zones,
    )


@admin_bp.route("/admin/analytics/export")
def export_analytics_csv():
    """Export incident summary CSV for monthly/yearly reporting."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "incident_id", "reported_at_utc", "status", "emergency_category", "severity_level",
        "trigger_source", "risk_category_at_alert", "latitude", "longitude",
        "escalated", "escalation_level", "rescue_team",
    ])
    for a in SOSAlert.query.order_by(SOSAlert.reported_at.desc()).all():
        writer.writerow([
            a.incident_id,
            a.reported_at.isoformat() if a.reported_at else "",
            a.status,
            a.emergency_category,
            a.severity_level,
            a.trigger_source,
            a.risk_category_at_alert,
            a.latitude,
            a.longitude,
            a.escalated,
            a.escalation_level,
            a.rescue_team.team_code if a.rescue_team else "",
        ])
    db.session.add(audit("analytics_exported", "report", "csv", "Admin exported incident CSV"))
    db.session.commit()
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=touristsafe_incidents_report.csv"},
    )


@admin_bp.route("/admin/notifications")
def notifications_log():
    channel_filter = request.args.get("channel", "").strip()
    status_filter = request.args.get("status", "").strip()
    q = request.args.get("q", "").strip()
    query = Notification.query
    if channel_filter:
        query = query.filter_by(channel=channel_filter)
    if status_filter:
        query = query.filter_by(status=status_filter)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Notification.recipient.ilike(like),
            Notification.subject.ilike(like),
            Notification.provider_detail.ilike(like),
        ))
    pagination = query.order_by(Notification.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25, error_out=False
    )
    return render_template(
        "admin/notifications.html", notifications=pagination.items, pagination=pagination,
        stats=delivery_stats(), channel_filter=channel_filter,
        status_filter=status_filter, q=q,
    )


@admin_bp.route("/admin/notifications/retry", methods=["POST"])
def retry_notifications():
    result = retry_failed_notifications()
    db.session.add(audit("notifications_retried", "notification", "batch", json.dumps(result)))
    db.session.commit()
    flash(
        f"Retry complete: {result['attempted']} attempted, {result['sent']} sent, "
        f"{result['failed']} failed, {result['skipped']} skipped.",
        "info",
    )
    return redirect(url_for("admin.notifications_log"))


@admin_bp.route("/admin/audit-logs")
def audit_logs():
    action_filter = request.args.get("action", "").strip()
    q = request.args.get("q", "").strip()
    query = AuditLog.query
    if action_filter:
        query = query.filter(AuditLog.action.ilike(f"%{action_filter}%"))
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            AuditLog.entity_type.ilike(like),
            AuditLog.entity_id.ilike(like),
            AuditLog.details.ilike(like),
        ))
    pagination = query.order_by(AuditLog.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=50, error_out=False
    )
    return render_template(
        "admin/audit_logs.html", logs=pagination.items, pagination=pagination,
        action_filter=action_filter, q=q,
    )


@admin_bp.route("/admin/qr-kiosk")
def qr_kiosk():
    hub_code = (request.args.get("hub") or "JAIPUR-HUB-01").strip()[:48]
    reg_url = url_for("auth.register", qr=hub_code, _external=True)
    qr_payload = reg_url if len(reg_url.encode("utf-8")) <= 130 else f"TSAFE-HUB:{hub_code}"
    qr_svg = generate_qr_svg(qr_payload)
    return render_template("admin/qr_kiosk.html", hub_code=hub_code, reg_url=reg_url, qr_svg=qr_svg)


def _average_response(alerts):
    durations = [
        (a.acknowledged_at - a.reported_at).total_seconds() / 60
        for a in alerts if a.acknowledged_at and a.reported_at
    ]
    return round(sum(durations) / len(durations), 1) if durations else 0


@admin_bp.route("/admin/reports")
def reports():
    q = request.args.get("q", "").strip()
    query = IncidentReport.query
    if q:
        like = f"%{q}%"
        query = query.outerjoin(SOSAlert, IncidentReport.sos_alert_id == SOSAlert.id).filter(or_(
            IncidentReport.report_code.ilike(like),
            IncidentReport.title.ilike(like),
            SOSAlert.incident_id.ilike(like),
        ))
    pagination = query.order_by(IncidentReport.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25, error_out=False
    )
    return render_template(
        "admin/reports.html", reports=pagination.items, pagination=pagination, q=q,
    )
