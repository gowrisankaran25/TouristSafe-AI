"""End-to-end workflow tests for maps, contacts, SOS, admin and rescue."""
from __future__ import annotations

from app.models import EmergencyContact, LocationHistory, RiskZone, SafeZone, SOSAlert, SOSStatus


def login(client, username, password="Test@12345"):
    return client.post("/login", data={"identity": username, "password": password})


def test_location_requires_consent(client, tourist):
    login(client, "testtourist")
    response = client.post("/api/location/update", json={"latitude": 26.9, "longitude": 75.8, "accuracy": 10})
    assert response.status_code == 403
    assert response.get_json()["error"]


def test_location_update_with_consent(client, tourist, app):
    login(client, "testtourist")
    with app.app_context():
        tourist.location_sharing = True
        from app.extensions import db
        db.session.commit()
    response = client.post("/api/location/update", json={"latitude": 26.9124, "longitude": 75.7873, "accuracy": 12})
    assert response.status_code == 200
    with app.app_context():
        assert LocationHistory.query.count() == 1
        tourist = __import__("app.models", fromlist=["User"]).User.query.filter_by(username="testtourist").first()
        assert abs(tourist.last_latitude - 26.9124) < 0.001


def test_contact_crud(client, tourist, app):
    login(client, "testtourist")
    assert client.get("/tourist/contacts").status_code == 200
    response = client.post("/tourist/contacts/add", data={
        "name": "Test Contact", "phone": "+919999999999", "relationship": "Friend", "email": "",
    }, follow_redirects=True)
    assert response.status_code == 200
    with app.app_context():
        contact = EmergencyContact.query.filter_by(name="Test Contact").first()
        assert contact is not None
        assert client.get(f"/tourist/contacts/{contact.id}/edit").status_code == 200
        client.post(f"/tourist/contacts/{contact.id}/delete")
        assert EmergencyContact.query.count() == 0


def test_sos_creation_and_admin_workflow(client, tourist, admin, app):
    from app.models import RescueTeam, User
    login(client, "testtourist")
    response = client.post("/emergency/sos", data={
        "latitude": "26.9124", "longitude": "75.7873", "accuracy": "12",
        "description": "Demo emergency", "confirm": "y",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"recorded" in response.data.lower()
    with app.app_context():
        alert = SOSAlert.query.first()
        assert alert and alert.status == SOSStatus.PENDING.value
        alert_id = alert.id
        team = RescueTeam(name="Test Team", team_code="TESTM", phone="+919999999999")
        db = __import__("app.extensions", fromlist=["db"]).db
        db.session.add(team)
        db.session.flush()
        member = User(username="teamuser", email="team@example.com", role="rescue", team_id=team.id)
        member.set_password("Test@12345")
        db.session.add(member)
        db.session.commit()
        team_id = team.id
    client.get("/logout")
    login(client, "testadmin")
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/admin/incidents").status_code == 200
    client.post(f"/admin/incidents/{alert_id}/acknowledge")
    client.post(f"/admin/incidents/{alert_id}/assign", data={"rescue_team_id": str(team_id)})
    with app.app_context():
        alert = db.session.get(SOSAlert, alert_id)
        assert alert.status == SOSStatus.ASSIGNED.value
        assert alert.rescue_team_id == team.id
    client.get("/logout")
    login(client, "teamuser")
    assert client.get("/rescue/dashboard").status_code == 200
    client.post(f"/rescue/incidents/{alert_id}/update", data={"status": "In Progress", "notes": "En route"})
    with app.app_context():
        alert = db.session.get(SOSAlert, alert_id)
        assert alert.status == SOSStatus.IN_PROGRESS.value
        assert "En route" in alert.resolution_notes


def test_zones_api_requires_auth(client):
    assert client.get("/api/zones.json").status_code in (401, 403)


def test_zones_api_returns_seeded_data(client, tourist, app):
    login(client, "testtourist")
    from app.extensions import db
    with app.app_context():
        db.session.add(SafeZone(name="Hospital", latitude=26.9, longitude=75.8, radius_m=500, category="hospital", source="test"))
        db.session.add(RiskZone(name="Risk", latitude=26.91, longitude=75.81, radius_m=500, risk_level="High", source="test"))
        db.session.commit()
    data = client.get("/api/zones.json").get_json()
    assert len(data["safe_zones"]) == 1
    assert data["risk_zones"][0]["level"] == "High"
