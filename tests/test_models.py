"""Database model constraints and relationships."""
from __future__ import annotations

from datetime import date

from app.models import (
    EmergencyContact, LocationHistory, RescueTeam, RiskZone, Role, SafeZone,
    SOSAlert, SOSStatus, User,
)


def test_password_hashing(app):
    with app.app_context():
        user = User(username="hasher", email="hasher@example.com", role=Role.TOURIST.value)
        user.set_password("MySecret@123")
        assert user.password_hash != "MySecret@123"
        assert user.check_password("MySecret@123")
        assert not user.check_password("wrong")


def test_contact_phone_validation(app):
    assert EmergencyContact.valid_phone("+91 98765 43210")
    assert not EmergencyContact.valid_phone("abc123")
    assert not EmergencyContact.valid_phone("12")


def test_sos_incident_id_unique(app, tourist):
    with app.app_context():
        ids = {SOSAlert.generate_incident_id() for _ in range(50)}
        assert len(ids) == 50
        assert all(value.startswith("TSA-") for value in ids)


def test_zone_relationships_and_constraints(app):
    with app.app_context():
        zone = SafeZone(
            name="Test Hospital", category="hospital", latitude=26.9, longitude=75.8,
            radius_m=500, source="test", verified_on=date(2026, 1, 1),
        )
        risk = RiskZone(
            name="Test Risk", risk_level="High", latitude=26.91, longitude=75.81,
            radius_m=400, source="test",
        )
        db_session = __import__("app.extensions", fromlist=["db"]).db
        db_session.session.add_all([zone, risk])
        db_session.session.commit()
        assert zone.to_dict()["category"] == "hospital"
        assert risk.to_dict()["level"] == "High"


def test_status_transitions(app, tourist):
    with app.app_context():
        alert = SOSAlert(
            incident_id="TSA-TEST-0001", user_id=tourist.id,
            latitude=26.9, longitude=75.8, status=SOSStatus.PENDING.value,
        )
        assert alert.can_transition_to(SOSStatus.ASSIGNED.value)
        assert not alert.can_transition_to("Unknown")
        assert alert.is_active
