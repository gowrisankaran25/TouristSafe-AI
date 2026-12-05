"""Chatbot web page and JSON API with persistent chat history."""
from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

from ..extensions import db
from ..models import ChatHistory
from .engine import get_response

chatbot_bp = Blueprint("chatbot", __name__)


@chatbot_bp.route("/tourist/chatbot")
@login_required
def chat_page():
    history = (
        ChatHistory.query.filter_by(user_id=current_user.id)
        .order_by(ChatHistory.created_at.desc()).limit(20).all()
    )
    return render_template("tourist/chatbot.html", history=list(reversed(history)))


@chatbot_bp.route("/api/chat", methods=["POST"])
@login_required
def api_chat():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Please enter a message."}), 400
    if len(message) > 1000:
        return jsonify({"error": "Message is too long (maximum 1000 characters)."}), 400
    language = data.get("language") or current_user.preferred_language or "en"
    result = get_response(
        message,
        language=language,
        lat=current_user.last_latitude,
        lng=current_user.last_longitude,
    )
    entry = ChatHistory(
        user_id=current_user.id,
        message=message,
        response=result["response"],
        intent=result["intent"],
        language=language,
    )
    db.session.add(entry)
    db.session.commit()
    return jsonify({**result, "id": entry.id})


@chatbot_bp.route("/api/chat/history")
@login_required
def api_chat_history():
    rows = (
        ChatHistory.query.filter_by(user_id=current_user.id)
        .order_by(ChatHistory.created_at.desc()).limit(50).all()
    )
    return jsonify({"history": [{
        "id": c.id, "message": c.message, "response": c.response,
        "intent": c.intent, "language": c.language,
        "created_at": c.created_at.isoformat(),
    } for c in rows]})


@chatbot_bp.route("/api/chat/feedback", methods=["POST"])
@login_required
def api_chat_feedback():
    data = request.get_json(silent=True) or {}
    entry_id = data.get("id")
    if not isinstance(entry_id, int) or isinstance(entry_id, bool):
        return jsonify({"error": "A valid message id is required."}), 400
    entry = db.session.get(ChatHistory, entry_id)
    if not entry or entry.user_id != current_user.id:
        return jsonify({"error": "Message not found."}), 404
    entry.helpful = bool(data.get("helpful"))
    db.session.commit()
    return jsonify({"message": "Thanks for your feedback."})
