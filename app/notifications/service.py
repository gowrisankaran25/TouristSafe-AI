"""Advanced notification delivery service (In-App, Email, SMS, Firebase Push, Socket.IO).

Email, SMS, and FCM Push are *only* attempted when valid credentials/configuration
are present. Otherwise a notification row is stored with status ``Skipped`` and a
clear explanation — the app never claims an external alert was dispatched.
Includes delivery tracking, retry scheduling, and escalation alerts.
"""
from __future__ import annotations

import json
from datetime import timedelta

import requests
from flask import current_app
from sqlalchemy import func, or_

from ..extensions import db, mail, socketio
from ..models import Notification, NotificationChannel, Role, SOSAlert, User, utcnow
from ..utils import audit


def email_configured() -> bool:
    return bool(current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"))


def sms_configured() -> bool:
    return bool(
        current_app.config.get("SMS_GATEWAY_URL") and current_app.config.get("SMS_GATEWAY_API_KEY")
    )


def fcm_configured() -> bool:
    return bool(current_app.config.get("FCM_SERVER_KEY"))


def send_email(subject: str, recipients: list[str], body: str) -> tuple[bool, str]:
    """Send email through Flask-Mail. Returns (success, detail)."""
    recipients = [r for r in recipients if r]
    if not recipients:
        return False, "No recipients configured"
    if not email_configured():
        return False, "Email disabled: MAIL_USERNAME / MAIL_PASSWORD not configured"
    try:
        from flask_mail import Message

        msg = Message(subject=subject, recipients=recipients, body=body)
        mail.send(msg)
        return True, "Email accepted by configured SMTP server"
    except Exception as exc:
        return False, f"Email provider error: {type(exc).__name__}"


def send_sms(to: str, message: str) -> tuple[bool, str]:
    """Send SMS via a generic HTTP JSON gateway. Returns (success, detail)."""
    if not sms_configured():
        return False, "SMS disabled: SMS_GATEWAY_URL / SMS_GATEWAY_API_KEY not configured"
    try:
        response = requests.post(
            current_app.config["SMS_GATEWAY_URL"],
            json={
                "to": to,
                "message": message,
                "sender": current_app.config.get("SMS_SENDER_ID", "TSAFE"),
            },
            headers={"Authorization": f"Bearer {current_app.config['SMS_GATEWAY_API_KEY']}"},
            timeout=8,
        )
        if 200 <= response.status_code < 300:
            return True, f"SMS gateway accepted request (HTTP {response.status_code})"
        return False, f"SMS gateway rejected request (HTTP {response.status_code})"
    except requests.RequestException as exc:
        return False, f"SMS provider error: {type(exc).__name__}"


def send_fcm_push(token: str, title: str, body: str, data: dict | None = None) -> tuple[bool, str]:
    """Send push notification via Firebase Cloud Messaging when FCM_SERVER_KEY is set."""
    if not token:
        return False, "No FCM device token registered for recipient"
    if not fcm_configured():
        return False, "FCM disabled: FCM_SERVER_KEY not configured"
    try:
        response = requests.post(
            "https://fcm.googleapis.com/fcm/send",
            json={
                "to": token,
                "notification": {"title": title[:120], "body": body[:240]},
                "data": data or {},
            },
            headers={
                "Authorization": f"key={current_app.config['FCM_SERVER_KEY']}",
                "Content-Type": "application/json",
            },
            timeout=8,
        )
        if 200 <= response.status_code < 300:
            return True, f"FCM accepted push (HTTP {response.status_code})"
        return False, f"FCM rejected push (HTTP {response.status_code})"
    except requests.RequestException as exc:
        return False, f"FCM error: {type(exc).__name__}"


def _record(
    channel,
    recipient,
    subject,
    message,
    status,
    detail,
    user_id=None,
    alert_id=None,
    last_error="",
):
    next_retry = (utcnow() + timedelta(minutes=2)) if status == "Failed" else None
    note = Notification(
        user_id=user_id,
        sos_alert_id=alert_id,
        channel=channel,
        recipient=recipient or "",
        subject=subject[:200],
        message=message,
        status=status,
        provider_detail=detail[:255],
        sent_at=utcnow() if status == "Sent" else None,
        next_retry_at=next_retry,
        last_error=last_error[:255],
    )
    db.session.add(note)
    return note


def create_in_app_notification(user_id, subject, message, alert_id=None):
    """Store a notification visible in the recipient's dashboard and emit live Socket.IO event."""
    note = _record(
        NotificationChannel.IN_APP.value,
        "",
        subject,
        message,
        "Sent",
        "Stored in application inbox",
        user_id=user_id,
        alert_id=alert_id,
    )
    try:
        socketio.emit(
            "in_app_notification",
            {"subject": subject, "message": message[:240], "alert_id": alert_id},
            to=f"user_{user_id}",
        )
    except Exception:
        pass
    return note


def broadcast_admin_event(event: str, payload: dict):
    """Emit a real-time event to the admin room (best effort, never fatal)."""
    try:
        socketio.emit(event, payload, to="admins")
    except Exception:
        current_app.logger.warning("Realtime broadcast unavailable")


def broadcast_rescue_event(event: str, payload: dict):
    """Emit a real-time event to the rescue room."""
    try:
        socketio.emit(event, payload, to="rescue")
    except Exception:
        pass


def notify_new_sos(alert: SOSAlert) -> dict:
    """Notify administrators, emergency contacts and FCM devices about a new SOS."""
    tourist = alert.tourist
    link = f"/admin/incidents/{alert.id}"
    subject = f"🚨 SOS {alert.incident_id} [{alert.severity_level}] — {tourist.display_name}"
    body = (
        f"Emergency alert {alert.incident_id} ({alert.emergency_category.upper()} / {alert.severity_level})\n"
        f"Trigger: {alert.trigger_source}\n"
        f"Tourist: {tourist.display_name} ({tourist.username})\n"
        f"Phone: {tourist.phone or 'not provided'}\n"
        f"Location: {alert.latitude:.6f}, {alert.longitude:.6f}\n"
        f"Map: {alert.map_url()}\n"
        f"Time: {alert.reported_at.strftime('%Y-%m-%d %H:%M UTC')}\n"
        f"Note: {alert.description or 'No additional detail'}\n\n"
        "This is an in-app alert. No police or ambulance has been dispatched automatically. "
        "Call 112 (India) for immediate danger."
    )

    summary = {"in_app_admins": 0, "emails": 0, "sms": 0, "push": 0, "skipped": 0}

    # 1. In-app + optional FCM push for every active administrator
    admins = User.query.filter_by(role=Role.ADMIN.value, is_active=True).all()
    for admin in admins:
        create_in_app_notification(admin.id, subject, body, alert.id)
        summary["in_app_admins"] += 1
        if admin.fcm_token:
            ok, detail = send_fcm_push(admin.fcm_token, subject, body, {"alert_id": alert.id})
            _record(
                NotificationChannel.PUSH.value,
                admin.fcm_token[:32],
                subject,
                body,
                "Sent" if ok else ("Failed" if fcm_configured() else "Skipped"),
                detail,
                user_id=admin.id,
                alert_id=alert.id,
            )
            summary["push" if ok else "skipped"] += 1

    # 2. Email to configured monitoring inboxes
    recipients = list(current_app.config.get("ALERT_EMAIL_RECIPIENTS", []))
    for admin in admins:
        if admin.email:
            recipients.append(admin.email)
    if recipients:
        ok, detail = send_email(subject, list(dict.fromkeys(recipients)), body)
        status = "Sent" if ok else ("Failed" if email_configured() else "Skipped")
        for recipient in dict.fromkeys(recipients):
            _record(
                NotificationChannel.EMAIL.value,
                recipient,
                subject,
                body,
                status,
                detail,
                alert_id=alert.id,
                last_error="" if ok else detail,
            )
        summary["emails" if ok else "skipped"] += len(set(recipients))

    # 3. Emergency contacts (SMS + optional Email)
    for contact in tourist.emergency_contacts:
        contact_message = (
            f"{tourist.display_name} has triggered an emergency alert ({alert.incident_id}). "
            f"Location: {alert.map_url()}. Please call them or dial 112 (India) if they are in immediate danger."
        )
        if sms_configured() and contact.phone:
            ok, detail = send_sms(contact.phone, contact_message)
            _record(
                NotificationChannel.SMS.value,
                contact.phone,
                subject,
                contact_message,
                "Sent" if ok else "Failed",
                detail,
                user_id=tourist.id,
                alert_id=alert.id,
                last_error="" if ok else detail,
            )
            summary["sms" if ok else "skipped"] += 1
        else:
            _record(
                NotificationChannel.SMS.value,
                contact.phone,
                subject,
                contact_message,
                "Skipped",
                "SMS disabled: no verified SMS gateway credentials configured",
                user_id=tourist.id,
                alert_id=alert.id,
            )
            summary["skipped"] += 1
        if contact.notify_by_email and contact.email:
            ok, detail = send_email(subject, [contact.email], contact_message)
            status = "Sent" if ok else ("Failed" if email_configured() else "Skipped")
            _record(
                NotificationChannel.EMAIL.value,
                contact.email,
                subject,
                contact_message,
                status,
                detail,
                user_id=tourist.id,
                alert_id=alert.id,
                last_error="" if ok else detail,
            )
            summary["emails" if ok else "skipped"] += 1

    # 4. Real-time push to admin dashboards
    broadcast_admin_event("sos_alert", {
        "incident_id": alert.incident_id,
        "alert_id": alert.id,
        "tourist": tourist.display_name,
        "category": alert.emergency_category,
        "severity": alert.severity_level,
        "trigger_source": alert.trigger_source,
        "lat": alert.latitude,
        "lng": alert.longitude,
        "status": alert.status,
        "time": alert.reported_at.isoformat(),
        "link": link,
    })
    db.session.add(audit(
        "sos_notifications_processed", "sos_alert", alert.incident_id,
        json.dumps(summary), actor_id=tourist.id,
    ))
    return summary


def notify_status_change(alert: SOSAlert, new_status: str):
    """Inform the tourist and rescue team when an incident status changes."""
    subject = f"Incident {alert.incident_id} updated to {new_status}"
    message = (
        f"Your emergency alert {alert.incident_id} is now: {new_status}. "
        "You can view details in your TouristSafe AI dashboard. "
        "If you are in immediate danger, call 112 (India)."
    )
    create_in_app_notification(alert.user_id, subject, message, alert.id)
    if alert.tourist and alert.tourist.fcm_token:
        ok, detail = send_fcm_push(alert.tourist.fcm_token, subject, message, {"alert_id": alert.id})
        _record(
            NotificationChannel.PUSH.value,
            alert.tourist.fcm_token[:32],
            subject,
            message,
            "Sent" if ok else ("Failed" if fcm_configured() else "Skipped"),
            detail,
            user_id=alert.user_id,
            alert_id=alert.id,
        )
    if alert.rescue_team:
        for member in alert.rescue_team.rescue_users:
            if member.is_active:
                create_in_app_notification(member.id, subject, message, alert.id)
    broadcast_admin_event("incident_update", {
        "incident_id": alert.incident_id, "alert_id": alert.id, "status": new_status,
    })


def notify_escalation(alert: SOSAlert):
    """Notify admins and primary contacts when an unacknowledged SOS escalates."""
    subject = f"⚠️ ESCALATED (L{alert.escalation_level}): {alert.incident_id}"
    message = (
        f"SOS alert {alert.incident_id} remained unacknowledged beyond the SLA window and has "
        f"escalated to Level {alert.escalation_level}. Immediate admin review requested."
    )
    admins = User.query.filter_by(role=Role.ADMIN.value, is_active=True).all()
    for admin in admins:
        create_in_app_notification(admin.id, subject, message, alert.id)
    broadcast_admin_event("sos_escalated", {
        "incident_id": alert.incident_id,
        "alert_id": alert.id,
        "level": alert.escalation_level,
    })


def notify_geofence_event(user: User, zone_name: str, zone_type: str, event_type: str):
    """Create an in-app and realtime geofence alert for the tourist (and admins if restricted)."""
    subject = f"Geofence Alert: {zone_name}"
    if zone_type == "restricted":
        message = f"Restricted Area Warning: you entered '{zone_name}'. Leave or proceed only with official authorization."
    elif zone_type == "risk":
        message = f"Risk Zone Alert: you entered '{zone_name}'. Stay alert and follow safety guidance."
    else:
        message = f"Safe Zone Nearby: you entered '{zone_name}'."
    create_in_app_notification(user.id, subject, message)
    if zone_type == "restricted":
        admins = User.query.filter_by(role=Role.ADMIN.value, is_active=True).all()
        for admin in admins:
            create_in_app_notification(
                admin.id,
                f"Restricted Zone Entry: {user.display_name}",
                f"Tourist {user.display_name} entered restricted area '{zone_name}'.",
            )
        broadcast_admin_event("geofence_restricted", {
            "user_id": user.id, "tourist": user.display_name, "zone_name": zone_name,
        })


def retry_failed_notifications(limit: int = 25) -> dict:
    """Retry Failed/Skipped notifications that have remaining retry budget."""
    now = utcnow()
    # Skipped notifications are retried too: a provider may be configured after
    # the original attempt failed. Backoff below prevents burning the budget
    # every minute while a provider stays unconfigured.
    pending = (
        Notification.query.filter(
            Notification.status.in_(["Failed", "Skipped"]),
            Notification.retry_count < Notification.max_retries,
            or_(Notification.next_retry_at.is_(None), Notification.next_retry_at <= now),
        )
        .order_by(Notification.created_at.asc())
        .limit(limit)
        .all()
    )
    stats = {"attempted": 0, "sent": 0, "failed": 0, "skipped": 0}
    for note in pending:
        stats["attempted"] += 1
        note.retry_count += 1
        if note.channel == NotificationChannel.EMAIL.value:
            if not email_configured():
                note.status = "Skipped"
                note.provider_detail = "Email disabled during retry"
                note.last_error = note.provider_detail[:255]
                note.next_retry_at = now + timedelta(minutes=2 ** note.retry_count)
                stats["skipped"] += 1
                continue
            ok, detail = send_email(note.subject, [note.recipient], note.message)
        elif note.channel == NotificationChannel.SMS.value:
            if not sms_configured():
                note.status = "Skipped"
                note.provider_detail = "SMS disabled during retry"
                note.last_error = note.provider_detail[:255]
                note.next_retry_at = now + timedelta(minutes=2 ** note.retry_count)
                stats["skipped"] += 1
                continue
            ok, detail = send_sms(note.recipient, note.message)
        elif note.channel == NotificationChannel.PUSH.value:
            if not fcm_configured():
                note.status = "Skipped"
                note.provider_detail = "FCM disabled during retry"
                note.last_error = note.provider_detail[:255]
                note.next_retry_at = now + timedelta(minutes=2 ** note.retry_count)
                stats["skipped"] += 1
                continue
            ok, detail = send_fcm_push(note.recipient, note.subject, note.message)
        else:
            ok, detail = True, "In-app notification available"

        if ok:
            note.status = "Sent"
            note.sent_at = now
            note.provider_detail = detail[:255]
            note.last_error = ""
            note.next_retry_at = None
            stats["sent"] += 1
        else:
            note.status = "Failed"
            note.last_error = detail[:255]
            note.provider_detail = detail[:255]
            note.next_retry_at = now + timedelta(minutes=2 ** note.retry_count)
            stats["failed"] += 1

    db.session.commit()
    return stats


def delivery_stats() -> dict:
    """Return aggregated notification delivery metrics using SQL aggregation."""
    rows = (
        db.session.query(Notification.status, Notification.channel, func.count(Notification.id))
        .group_by(Notification.status, Notification.channel)
        .all()
    )
    by_status = {"Sent": 0, "Failed": 0, "Skipped": 0, "Queued": 0}
    by_channel = {"in_app": 0, "email": 0, "sms": 0, "push": 0}
    total = 0
    for status, channel, count in rows:
        total += count
        by_status[status] = by_status.get(status, 0) + count
        by_channel[channel] = by_channel.get(channel, 0) + count
    return {
        "total": total,
        "by_status": by_status,
        "by_channel": by_channel,
        "email_configured": email_configured(),
        "sms_configured": sms_configured(),
        "fcm_configured": fcm_configured(),
    }


def unread_count(user_id: int) -> int:
    """Unread notifications created in the last 30 days."""
    cutoff = utcnow() - timedelta(days=30)
    return Notification.query.filter(
        Notification.user_id == user_id,
        Notification.created_at >= cutoff,
        Notification.is_read.is_(False),
    ).count()
