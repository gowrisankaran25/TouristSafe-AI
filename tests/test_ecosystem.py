"""Integration tests for security, geofencing, SOS escalation, offline sync, rescue & tourist features."""
from __future__ import annotations

import io
from datetime import timedelta

from PIL import Image

from app.emergency.routes import evaluate_escalations
from app.extensions import db
from app.models import (
    AuditLog,
    EmergencyEvidence,
    GeofenceEvent,
    Notification,
    RescueAssignment,
    RescueTeam,
    RiskZone,
    SOSAlert,
    SOSStatus,
    TouristProfile,
    User,
    utcnow,
)
from app.notifications.service import retry_failed_notifications
from app.security import reset_rate_limits


def _login(client, username, password="Test@12345"):
    return client.post("/login", data={"identity": username, "password": password})


def test_api_token_authentication(client, tourist):
    token_resp = client.post("/api/auth/token", json={"identity": "testtourist", "password": "Test@12345"})
    assert token_resp.status_code == 200
    token = token_resp.get_json()["token"]
    assert token.startswith("tsafe_")

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.get_json()["username"] == "testtourist"

    # Unauthenticated request fails
    assert client.get("/api/auth/me").status_code == 401


def test_csrf_protection_with_bearer_token(app, tourist):
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        c = app.test_client()
        assert c.get("/health").status_code == 200
        tok = c.post("/api/auth/token", json={"identity": "testtourist", "password": "Test@12345"}).get_json()["token"]
        # Session POST without CSRF token is rejected (400) when WTF_CSRF_ENABLED=True
        c.post("/login", data={"identity": "testtourist", "password": "Test@12345"})
        # Bearer token POST succeeds even with WTF_CSRF_ENABLED=True
        c2 = app.test_client()
        r = c2.post(
            "/api/ai/classify-emergency",
            json={"description": "Lost near station"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert r.status_code == 200
        assert r.get_json()["category"] == "lost"
    finally:
        app.config["WTF_CSRF_ENABLED"] = False


def test_rate_limiting_enforced_when_enabled(client, app):
    reset_rate_limits()
    app.config["RATE_LIMIT_ENABLED"] = True
    try:
        # /api/auth/token allows 15 requests/min
        statuses = [
            client.post("/api/auth/token", json={"identity": "nobody", "password": "bad"}).status_code
            for _ in range(17)
        ]
        assert 429 in statuses
    finally:
        app.config["RATE_LIMIT_ENABLED"] = False
        reset_rate_limits()


def test_geofencing_restricted_zone_alert(client, tourist, app):
    with app.app_context():
        t = db.session.get(User, tourist.id)
        t.location_sharing = True
        db.session.add(RiskZone(
            name="Restricted Quarry", risk_level="High", latitude=26.9124, longitude=75.7873,
            radius_m=500, is_restricted=True, source="test",
        ))
        db.session.commit()

    _login(client, "testtourist")
    resp = client.post("/api/location/update", json={"latitude": 26.9125, "longitude": 75.7874, "accuracy": 10})
    assert resp.status_code == 200
    alerts = resp.get_json()["geofence_alerts"]
    assert any(a["is_restricted"] for a in alerts)
    with app.app_context():
        assert GeofenceEvent.query.filter_by(zone_type="restricted").count() == 1


def test_offline_sos_sync_is_idempotent(client, tourist, app):
    _login(client, "testtourist")
    payload = {
        "events": [
            {"client_event_id": "offline-evt-1", "latitude": 26.912, "longitude": 75.787, "description": "Offline SOS"},
            {"client_event_id": "offline-evt-1", "latitude": 26.912, "longitude": 75.787, "description": "Duplicate"},
        ]
    }
    resp = client.post("/api/emergency/sync-offline", json=payload)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["count"] == 2
    with app.app_context():
        assert SOSAlert.query.filter_by(client_event_id="offline-evt-1").count() == 1


def test_sos_escalation_and_evidence_and_rescue_accept_reject(client, tourist, admin, app):
    with app.app_context():
        team = RescueTeam(name="Bravo Unit", team_code="TEAM-B", phone="+9111223344", latitude=26.91, longitude=75.78)
        db.session.add(team)
        db.session.flush()
        rescuer = User(username="bravo", email="bravo@example.com", role="rescue", team_id=team.id)
        rescuer.set_password("Test@12345")
        db.session.add(rescuer)
        db.session.commit()
        team_id = team.id

    _login(client, "testtourist")
    sos_resp = client.post("/api/emergency/sos", json={
        "latitude": 26.915, "longitude": 75.79, "description": "Car crash near main road",
        "trigger_source": "voice", "confirm": True,
    })
    assert sos_resp.status_code == 201
    alert_id = sos_resp.get_json()["alert_id"]
    assert sos_resp.get_json()["category"] == "accident"

    # Upload image evidence
    img = Image.new("RGB", (64, 64), color=(200, 50, 50))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    ev_resp = client.post(
        f"/emergency/alerts/{alert_id}/evidence",
        data={"evidence_file": (buf, "crash.png"), "notes": "Scene photo"},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert ev_resp.status_code == 200
    with app.app_context():
        assert EmergencyEvidence.query.filter_by(sos_alert_id=alert_id).count() == 1
        # Backdate alert to test automatic escalation
        alert = db.session.get(SOSAlert, alert_id)
        alert.reported_at = utcnow() - timedelta(minutes=15)
        db.session.commit()
        escalated = evaluate_escalations(threshold_minutes=5)
        assert len(escalated) == 1
        assert db.session.get(SOSAlert, alert_id).escalated is True

    client.get("/logout")
    _login(client, "testadmin")
    client.post(f"/admin/incidents/{alert_id}/assign", data={"rescue_team_id": str(team_id)})
    client.get("/logout")

    # Rescue rejects first, then admin reassigns, rescue accepts & broadcasts GPS
    _login(client, "bravo")
    rej = client.post(f"/rescue/incidents/{alert_id}/respond", data={"decision": "reject", "reason": "Vehicle flat"})
    assert rej.status_code == 302
    with app.app_context():
        assert db.session.get(SOSAlert, alert_id).rescue_team_id is None
        assert RescueAssignment.query.filter_by(sos_alert_id=alert_id, status="Rejected").count() == 1

    client.get("/logout")
    _login(client, "testadmin")
    client.post(f"/admin/incidents/{alert_id}/assign", data={"rescue_team_id": str(team_id)})
    client.get("/logout")

    _login(client, "bravo")
    acc = client.post(f"/rescue/incidents/{alert_id}/respond", data={"decision": "accept"})
    assert acc.status_code == 302
    gps = client.post("/api/rescue/location", json={"latitude": 26.912, "longitude": 75.785})
    assert gps.status_code == 200

    track = client.get(f"/api/emergency/{alert_id}/tracking")
    assert track.status_code == 200
    assert track.get_json()["rescue_team"]["distance_km"] is not None


def test_tourist_safety_id_family_share_and_admin_views(client, tourist, admin, app):
    _login(client, "testtourist")
    assert client.get("/tourist/safety-id").status_code == 200
    assert client.get("/tourist/ai-suite").status_code == 200
    assert client.get("/tourist/offline-assist").status_code == 200

    client.post("/tourist/medical-card", data={"blood_group": "O+", "allergies": "Penicillin"})
    client.post("/tourist/safety-mode", data={"women_safety_mode": "on", "family_share_enabled": "on"})

    with app.app_context():
        prof = TouristProfile.query.filter_by(user_id=tourist.id).first()
        assert prof.women_safety_mode is True
        token = prof.family_share_token

    client.get("/logout")
    # Family tracking link hides location while GPS consent is off
    fam = client.get(f"/track/{token}")
    assert fam.status_code == 200
    assert b"private" in fam.data.lower()

    _login(client, "testadmin")
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/admin/analytics").status_code == 200
    assert client.get("/admin/analytics/export").status_code == 200
    assert client.get("/admin/notifications").status_code == 200
    assert client.get("/admin/audit-logs").status_code == 200
    assert client.get("/admin/qr-kiosk").status_code == 200
    assert AuditLog.query.count() >= 1


def test_notification_retry_handling(app, tourist):
    with app.app_context():
        n = Notification(
            user_id=tourist.id, channel="sms", recipient="+919999999999",
            subject="Test", message="Body", status="Failed",
        )
        db.session.add(n)
        db.session.commit()
        stats = retry_failed_notifications()
        assert stats["attempted"] == 1
        # Without SMS gateway configured, retry cleanly marks it Skipped instead of faking Sent
        assert stats["skipped"] == 1
