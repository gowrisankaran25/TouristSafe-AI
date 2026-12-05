"""Shared helpers: role guards, coordinate validation, audit trail helpers."""
from __future__ import annotations

import math
from functools import wraps

from flask import abort, flash, has_request_context, jsonify, request
from flask_login import current_user

from .extensions import db
from .models import AuditLog, Role
from .security import resolve_api_user


def role_required(*roles):
    """Restrict a route to the given roles (use role string values)."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(403)
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def admin_required(view):
    return role_required(Role.ADMIN.value)(view)


def tourist_required(view):
    return role_required(Role.TOURIST.value)(view)


def api_role_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = resolve_api_user()
            if not user or not user.is_authenticated:
                return jsonify({"error": "Authentication required"}), 401
            if roles and user.role not in roles:
                return jsonify({"error": "Insufficient permissions"}), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator


def valid_coordinates(lat, lng) -> bool:
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    return -90 <= lat <= 90 and -180 <= lng <= 180 and not (lat == 0 and lng == 0)


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance in kilometres between two WGS84 points."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearby_zones(zones, lat, lng, radius_km=5.0, limit=10):
    """Return zones within a radius, sorted by distance."""
    results = []
    for zone in zones:
        distance = haversine_km(lat, lng, zone.latitude, zone.longitude)
        reach = max(radius_km, zone.radius_m / 1000.0)
        if distance <= reach:
            results.append((distance, zone))
    results.sort(key=lambda item: item[0])
    return [(zone, round(distance, 2)) for distance, zone in results[:limit]]


def audit(action, entity_type="", entity_id="", details="", actor_id=None):
    """Write an audit entry and flush it into the current transaction.

    Safe to call from CLI scripts outside a Flask request context.
    """
    resolved_actor = actor_id
    ip_address = ""
    if has_request_context():
        if resolved_actor is None and current_user.is_authenticated:
            resolved_actor = current_user.id
        ip_address = request.remote_addr or ""
    return AuditLog.record(
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
        actor_id=resolved_actor,
        ip_address=ip_address,
    )


def client_ip() -> str:
    """Best-effort client IP (never logged with personal location data)."""
    if not request:
        return ""
    return request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()[:64]


def flash_form_errors(form) -> None:
    for field, errors in form.errors.items():
        label = getattr(form, field).label.text if hasattr(form, field) else field
        for error in errors:
            flash(f"{label}: {error}", "danger")


def save_db_error(message="Could not save your changes. Please try again."):
    db.session.rollback()
    flash(message, "danger")
