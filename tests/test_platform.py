"""Tests for platform endpoints, geofence state transitions and consent boundaries."""
from __future__ import annotations

import io
import json
import os

import pytest
from flask import Flask

from app.extensions import db
from app.models import GeofenceEvent, RiskZone, SOSAlert, User


def login(client, username, password="Test@12345"):
    return client.post("/login", data={"identity": username, "password": password})


def test_health_offline_service_worker_and_manifest(client):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "ok"

    offline = client.get("/offline")
    assert offline.status_code == 200
    assert b"112" in offline.data

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers["Service-Worker-Allowed"] == "/"
    assert "no-cache" in sw.headers["Cache-Control"]

    manifest = client.get("/static/manifest.webmanifest")
    assert manifest.status_code == 200
    assert json.loads(manifest.data)["short_name"] == "TouristSafe"


def test_geofence_entry_exit_and_reentry(client, tourist, app):
    from app.tourist.routes import _evaluate_geofences

    login(client, "testtourist")
    with app.app_context():
        db.session.add(RiskZone(
            name="Test Risk", latitude=26.9, longitude=75.8, radius_m=500,
            risk_level="High", source="test",
        ))
        db.session.commit()
        user = db.session.get(User, tourist.id)

        _evaluate_geofences(user, 26.9, 75.8)
        db.session.commit()
        assert GeofenceEvent.query.filter_by(event_type="entered").count() == 1

        # Another ping inside the same zone must not create a duplicate alert.
        _evaluate_geofences(user, 26.9, 75.8)
        db.session.commit()
        assert GeofenceEvent.query.count() == 1

        # Leaving the zone resets the state.
        _evaluate_geofences(user, 27.5, 75.8)
        db.session.commit()
        assert GeofenceEvent.query.filter_by(event_type="exited").count() == 1

        # Re-entry is detected again instead of being suppressed.
        _evaluate_geofences(user, 26.9, 75.8)
        db.session.commit()
        assert GeofenceEvent.query.filter_by(event_type="entered").count() == 2


def test_sos_does_not_restore_location_without_consent(client, tourist, app):
    login(client, "testtourist")
    with app.app_context():
        user = db.session.get(User, tourist.id)
        user.location_sharing = False
        user.last_latitude = None
        user.last_longitude = None
        db.session.commit()

    client.post("/emergency/sos", data={
        "latitude": "26.9124", "longitude": "75.7873", "accuracy": "12",
        "description": "Consent boundary check", "confirm": "y",
    }, follow_redirects=True)

    with app.app_context():
        user = db.session.get(User, tourist.id)
        assert user.last_latitude is None
        assert user.last_longitude is None
        alert = SOSAlert.query.first()
        assert alert is not None
        assert abs(alert.latitude - 26.9124) < 0.001


def test_offline_sync_reports_accepted_and_rejected_event_ids(client, tourist):
    login(client, "testtourist")
    response = client.post("/api/emergency/sync-offline", json={"events": [
        {"client_event_id": "good-1", "latitude": 26.9, "longitude": 75.8, "trigger_source": "voice"},
        {"client_event_id": "bad-1", "latitude": 999, "longitude": 0},
    ]})
    assert response.status_code == 200
    data = response.get_json()
    assert data["accepted_event_ids"] == ["good-1"]
    assert data["rejected_event_ids"] == ["bad-1"]
    assert data["count"] == 1


def test_public_pages_are_fixed_dark_and_authenticated_pages_have_theme_switch(client, tourist):
    for path in ("/", "/login", "/register", "/offline", "/does-not-exist"):
        body = client.get(path).get_data(as_text=True)
        assert 'data-theme="dark"' in body
        assert "data-theme-set" not in body

    login(client, "testtourist")
    body = client.get("/tourist/dashboard").get_data(as_text=True)
    assert 'data-theme-set="light"' in body


def test_retrain_upload_rejects_non_csv_without_storing_file(client, admin, app):
    login(client, "testadmin")
    folder = app.config["DATASET_UPLOAD_FOLDER"]
    os.makedirs(folder, exist_ok=True)
    before = set(os.listdir(folder))

    response = client.post(
        "/api/admin/retrain-model",
        data={"dataset": (io.BytesIO(b"MZ\x90\x00not a csv"), "malware.exe")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert "Unsupported file type" in response.get_json()["error"]
    assert set(os.listdir(folder)) == before


def test_production_config_rejects_insecure_defaults():
    from config import ProductionConfig

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "dev-only-secret-change-in-production"
    app.config["DEMO_MODE"] = False
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        ProductionConfig.init_app(app)

    app.config["SECRET_KEY"] = "a-long-random-production-secret"
    app.config["DEMO_MODE"] = True
    with pytest.raises(RuntimeError, match="DEMO_MODE"):
        ProductionConfig.init_app(app)
