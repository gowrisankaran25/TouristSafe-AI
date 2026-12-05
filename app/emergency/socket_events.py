"""Socket.IO handlers for realtime admin/rescue dashboards."""
from __future__ import annotations

from flask import request
from flask_login import current_user
from flask_socketio import join_room

from ..extensions import socketio


@socketio.on("connect")
def handle_connect(auth=None):
    """Authenticate socket sessions using the Flask-Login session cookie."""
    if not current_user.is_authenticated:
        return False
    join_room(f"user_{current_user.id}")
    if current_user.is_admin:
        join_room("admins")
    if current_user.is_rescue:
        join_room("rescue")


@socketio.on("subscribe_admin")
def handle_admin_subscribe():
    if current_user.is_authenticated and current_user.is_admin:
        join_room("admins")
        return {"status": "subscribed"}
    return {"status": "denied"}


@socketio.on("ping_location")
def handle_location_ping(data=None):
    """Lightweight presence ping; location itself is sent via the HTTPS API."""
    if current_user.is_authenticated:
        return {"status": "ok", "user": current_user.username, "ip": request.remote_addr}
    return {"status": "unauthorized"}
