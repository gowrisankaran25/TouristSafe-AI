"""Socket.IO handlers for realtime admin/rescue dashboards."""
from __future__ import annotations

from flask import request
from flask_socketio import join_room

from ..extensions import db, socketio
from ..models import User
from ..security import resolve_api_user


def _token_from_handshake(auth=None) -> str:
    """Extract a Bearer/API token from the Socket.IO handshake."""
    if isinstance(auth, dict):
        for key in ("token", "api_token", "access_token"):
            value = auth.get(key)
            if value:
                return str(value).strip()
    header = request.headers.get("Authorization", "").strip()
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return (request.headers.get("X-API-Token") or request.args.get("token") or "").strip()


def _socket_user(auth=None):
    """Resolve the user from a session cookie or a stateless API token."""
    user = resolve_api_user()
    if user is not None and user.is_authenticated:
        return user
    token = _token_from_handshake(auth)
    return User.find_by_api_token(token) if token else None


def _connected_user():
    """Return the user stored in this Socket.IO session, if still valid."""
    session = socketio.get_session(request.sid) or {}
    user_id = session.get("user_id")
    if user_id:
        user = db.session.get(User, int(user_id))
        if user is not None and user.is_active:
            return user
    return None


@socketio.on("connect")
def handle_connect(auth=None):
    """Authenticate sockets with a session cookie or a Bearer/X-API-Token."""
    user = _socket_user(auth)
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    socketio.save_session(request.sid, {
        "user_id": user.id,
        "username": user.username,
        "role": user.role,
    })
    join_room(f"user_{user.id}")
    if user.is_admin:
        join_room("admins")
    if user.is_rescue:
        join_room("rescue")


@socketio.on("subscribe_admin")
def handle_admin_subscribe():
    user = _connected_user()
    if user is not None and user.is_admin:
        join_room("admins")
        return {"status": "subscribed"}
    return {"status": "denied"}


@socketio.on("ping_location")
def handle_location_ping(data=None):
    """Lightweight presence ping; location itself is sent via the HTTPS API."""
    user = _connected_user()
    if user is not None:
        return {"status": "ok", "user": user.username, "ip": request.remote_addr}
    return {"status": "unauthorized"}
