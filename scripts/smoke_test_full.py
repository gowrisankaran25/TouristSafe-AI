"""Deep smoke test: every route including details and state-changing POSTs."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import EmergencyContact, RescueTeam, RiskZone, SafeZone, SOSAlert, User  # noqa: E402
from scripts.seed_data import seed_database  # noqa: E402

failures = []


def check(label, response, allowed=(200, 302)):
    ok = response.status_code in allowed
    if not ok:
        failures.append((label, response.status_code))
    print(f"{'OK  ' if ok else 'FAIL'} {response.status_code:3} {label}")


if __name__ == "__main__":
    app = create_app("testing")
    with app.app_context():
        db.create_all()
        seed_database(include_demo_users=True)
        alert = SOSAlert.query.first()
        team = RescueTeam.query.first()
        safe = SafeZone.query.first()
        risk = RiskZone.query.first()
        tourist = User.query.filter_by(username="tourist").first()
        admin = User.query.filter_by(username="admin").first()
        contact = EmergencyContact.query.filter_by(user_id=tourist.id).first()
        c = app.test_client()

        # ---- public ----
        check("GET /health", c.get("/health"))
        check("GET /login", c.get("/login"))
        check("GET /register", c.get("/register"))

        # ---- tourist ----
        c.post("/login", data={"identity": "tourist", "password": "Tourist@123"})
        check(f"GET /tourist/alerts/{alert.id}", c.get(f"/tourist/alerts/{alert.id}"))
        if contact:
            check(f"GET /tourist/contacts/{contact.id}/edit", c.get(f"/tourist/contacts/{contact.id}/edit"))
        check("POST /tourist/contacts/add", c.post("/tourist/contacts/add", data={
            "name": "Smoke Contact", "phone": "+918888888888", "relationship": "Friend", "email": "",
        }))
        new_contact = EmergencyContact.query.filter_by(name="Smoke Contact").first()
        check(f"POST /tourist/contacts/{new_contact.id}/edit", c.post(
            f"/tourist/contacts/{new_contact.id}/edit", data={
                "name": "Smoke Contact 2", "phone": "+918888888888", "relationship": "Family", "email": "",
            }))
        check("POST /tourist/location/consent (on)", c.post("/tourist/location/consent", data={"sharing": "y"}))
        check("POST /api/location/update", c.post("/api/location/update", json={
            "latitude": 26.9124, "longitude": 75.7873, "accuracy": 12,
        }))
        check("GET /api/admin/locations.json", c.get("/api/admin/locations.json"), allowed=(200, 403))
        chat_id = c.post("/api/chat", json={"message": "Where is the nearest hospital?"}).get_json()["id"]
        check("POST /api/chat", c.post("/api/chat", json={"message": "How do I stay safe?"}))
        check("GET /api/chat/history", c.get("/api/chat/history"))
        check("POST /api/chat/feedback", c.post("/api/chat/feedback", json={"id": chat_id, "helpful": True}))
        check("POST /api/chat/feedback (no id)", c.post("/api/chat/feedback", json={}), allowed=(400,))
        check("POST /emergency/sos (no confirm)", c.post("/emergency/sos", data={
            "latitude": "26.9124", "longitude": "75.7873", "confirm": "",
        }))
        check("POST /emergency/sos (confirmed)", c.post("/emergency/sos", data={
            "latitude": "26.9124", "longitude": "75.7873", "accuracy": "12",
            "description": "Smoke test alert", "confirm": "y",
        }))
        check(f"POST /tourist/contacts/{new_contact.id}/delete", c.post(f"/tourist/contacts/{new_contact.id}/delete"))
        c.get("/logout")

        # ---- admin ----
        c.post("/login", data={"identity": "admin", "password": "Admin@123"})
        check(f"GET /admin/tourists/{tourist.id}", c.get(f"/admin/tourists/{tourist.id}"))
        check(f"GET /admin/incidents/{alert.id}", c.get(f"/admin/incidents/{alert.id}"))
        check(f"GET /admin/incidents/{alert.id}/report/print", c.get(f"/admin/incidents/{alert.id}/report/print"), allowed=(200, 302, 404))
        check(f"POST /admin/incidents/{alert.id}/acknowledge", c.post(f"/admin/incidents/{alert.id}/acknowledge"))
        check(f"POST /admin/incidents/{alert.id}/assign", c.post(
            f"/admin/incidents/{alert.id}/assign", data={"rescue_team_id": str(team.id)}))
        check(f"POST /admin/incidents/{alert.id}/status", c.post(
            f"/admin/incidents/{alert.id}/status", data={"status": "In Progress", "resolution_notes": "Smoke"}))
        check(f"POST /admin/incidents/{alert.id}/report", c.post(
            f"/admin/incidents/{alert.id}/report", data={
                "title": "Smoke Report", "summary": "Summary", "findings": "Findings", "status": "Draft"}))
        check(f"GET /admin/incidents/{alert.id}/report/print", c.get(f"/admin/incidents/{alert.id}/report/print"))
        check("GET /admin/reports", c.get("/admin/reports"))
        check(f"GET /admin/zones/safe/{safe.id}/edit", c.get(f"/admin/zones/safe/{safe.id}/edit"))
        check(f"POST /admin/zones/safe/{safe.id}/edit", c.post(f"/admin/zones/safe/{safe.id}/edit", data={
            "name": safe.name, "category": safe.category, "latitude": str(safe.latitude),
            "longitude": str(safe.longitude), "radius_m": str(safe.radius_m), "address": "",
            "contact_phone": "", "opening_hours": "", "verified_on": "2026-01-01",
            "source": "smoke", "is_active": "y", "description": "desc",
        }))
        check(f"GET /admin/zones/risk/{risk.id}/edit", c.get(f"/admin/zones/risk/{risk.id}/edit"))
        check("POST /admin/zones/safe/new", c.post("/admin/zones/safe/new", data={
            "name": "Smoke Safe Zone", "category": "hospital", "latitude": "26.91",
            "longitude": "75.79", "radius_m": "500", "source": "smoke", "is_active": "y",
        }))
        new_safe = SafeZone.query.filter_by(name="Smoke Safe Zone").first()
        check(f"POST /admin/zones/safe/{new_safe.id}/delete", c.post(f"/admin/zones/safe/{new_safe.id}/delete"))
        check(f"GET /admin/teams/{team.id}/edit", c.get(f"/admin/teams/{team.id}/edit"))
        check(f"POST /admin/teams/{team.id}/availability", c.post(
            f"/admin/teams/{team.id}/availability", data={"availability": "Busy"}))
        check("GET /api/admin/locations.json", c.get("/api/admin/locations.json"))
        check("POST /api/admin/retrain-model", c.post("/api/admin/retrain-model", json={}))
        c.get("/logout")

        # ---- rescue ----
        c.post("/login", data={"identity": "rescue", "password": "Rescue@123"})
        check(f"GET /rescue/incidents/{alert.id}", c.get(f"/rescue/incidents/{alert.id}"))
        check(f"POST /rescue/incidents/{alert.id}/update", c.post(
            f"/rescue/incidents/{alert.id}/update", data={"status": "Resolved", "notes": "Smoke resolved"}))

    print("\nFailures:", failures or "none")
    sys.exit(1 if failures else 0)
