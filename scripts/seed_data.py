"""Idempotent data seeding.

By default this seeds only the sample safe/risk zones and a demonstration
rescue team — **no demo accounts**. To create the old demo users for testing,
set ``SEED_DEMO_USERS=true`` or call ``seed_database(include_demo_users=True)``.

All map facilities are explicitly labelled as SAMPLE data — they are not
independently verified and must be replaced with authoritative sources.

Run: ``python scripts/seed_data.py`` or ``python -m flask --app run seed``.
"""
from __future__ import annotations

import os
from datetime import date, timedelta

import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import (  # noqa: E402
    ChatHistory, EmergencyContact, IncidentReport, LocationHistory, Notification,
    RescueTeam, RiskZone, Role, SafeZone, SOSAlert, SOSStatus, User, utcnow,
)

SOURCE = "Sample demonstration data — NOT independently verified. Replace with authoritative local data."


def _user(username, email, password, role, full_name, phone, **extra):
    user = User(
        username=username, email=email, full_name=full_name, phone=phone,
        role=role, **extra,
    )
    user.set_password(password)
    return user


def seed_database(include_demo_users: bool | None = None) -> dict:
    """Seed zones and (optionally) demo users. Safe to run repeatedly."""
    if include_demo_users is None:
        include_demo_users = os.environ.get(
            "SEED_DEMO_USERS", "false"
        ).strip().lower() in ("1", "true", "yes")

    counts = {"users": 0, "contacts": 0, "locations": 0, "safe_zones": 0,
              "risk_zones": 0, "teams": 0, "alerts": 0, "chat": 0}

    admin = None
    tourists: dict[str, User] = {}

    # --- Demo users (opt-in only) -------------------------------------------
    if include_demo_users:
        admin = User.query.filter_by(username="admin").first()
        if not admin:
            admin = _user("admin", "admin@touristsafe.ai", "Admin@123", Role.ADMIN.value,
                          "System Administrator", "+911122334455")
            db.session.add(admin)
            counts["users"] += 1

        for username, name, phone in [
            ("tourist", "Aarav Sharma", "+919876543210"),
            ("priya", "Priya Nair", "+919876543211"),
            ("rahul", "Rahul Verma", "+919876543212"),
        ]:
            user = User.query.filter_by(username=username).first()
            if not user:
                user = _user(username, f"{username}@touristsafe.ai", "Tourist@123",
                             Role.TOURIST.value, name, phone,
                             nationality="Indian", blood_group="O+",
                             address="Jaipur, Rajasthan", preferred_language="en")
                db.session.add(user)
                db.session.flush()
                user.ensure_tourist_profile()
                counts["users"] += 1
            else:
                user.ensure_tourist_profile()
            tourists[username] = user

    # --- Rescue team (always seeded, rescue login only in demo mode) ---------
    team = RescueTeam.query.filter_by(team_code="TEAM-A").first()
    if not team:
        team = RescueTeam(
            name="Alpha Rescue Unit", team_code="TEAM-A", phone="+911124681012",
            email="rescue@touristsafe.ai", base_location="Jaipur Central",
            latitude=26.9115, longitude=75.7881, availability="Available",
            members_count=3, notes="Sample rescue team — verify before operational use.",
        )
        db.session.add(team)
        db.session.flush()
        counts["teams"] += 1

    if include_demo_users:
        rescue_user = User.query.filter_by(username="rescue").first()
        if not rescue_user:
            rescue_user = _user("rescue", "rescue@touristsafe.ai", "Rescue@123",
                                Role.RESCUE.value, "Rescue Unit Alpha", "+911124681012",
                                team_id=team.id)
            db.session.add(rescue_user)
            counts["users"] += 1

    db.session.flush()

    # --- Demo-only personal data --------------------------------------------
    if include_demo_users and tourists:
        primary = tourists["tourist"]
        if not EmergencyContact.query.filter_by(user_id=primary.id, phone="+919999999901").first():
            db.session.add_all([
                EmergencyContact(user_id=primary.id, name="Sunita Sharma", phone="+919999999901",
                                 relationship="Parent", is_primary=True),
                EmergencyContact(user_id=primary.id, name="Rohan Sharma", phone="+919999999902",
                                 relationship="Friend", is_primary=False),
            ])
            counts["contacts"] += 2

        for user, lat, lng, minutes_ago in [
            (tourists["tourist"], 26.9124, 75.7873, 2),
            (tourists["priya"], 26.9200, 75.8100, 6),
            (tourists["rahul"], 26.9000, 75.7900, 3),
        ]:
            if not LocationHistory.query.filter_by(user_id=user.id).first():
                db.session.add(LocationHistory(
                    user_id=user.id, latitude=lat, longitude=lng, accuracy=12.5,
                    source="sample_gps", recorded_at=utcnow() - timedelta(minutes=minutes_ago),
                ))
                user.location_sharing = True
                user.last_latitude = lat
                user.last_longitude = lng
                user.last_location_accuracy = 12.5
                user.last_location_at = utcnow() - timedelta(minutes=minutes_ago)
                counts["locations"] += 1

        if not SOSAlert.query.filter_by(incident_id="TSA-DEMO-0001").first():
            alert1 = SOSAlert(
                incident_id="TSA-DEMO-0001", user_id=tourists["priya"].id,
                latitude=26.9200, longitude=75.8100, accuracy=15,
                status=SOSStatus.PENDING.value, description="Lost in the old city area.",
                reported_at=utcnow() - timedelta(minutes=18), risk_category_at_alert="High",
            )
            alert2 = SOSAlert(
                incident_id="TSA-DEMO-0002", user_id=tourists["rahul"].id,
                latitude=26.9000, longitude=75.7900, accuracy=20,
                status=SOSStatus.RESOLVED.value, description="Felt unsafe near station approach.",
                reported_at=utcnow() - timedelta(days=3), acknowledged_at=utcnow() - timedelta(days=3, minutes=-4),
                resolved_at=utcnow() - timedelta(days=3, minutes=-40),
                rescue_team_id=team.id, assigned_by_id=admin.id if admin else None,
                risk_category_at_alert="Medium",
                resolution_notes="Tourist escorted to hotel by rescue team. No medical aid required.",
            )
            db.session.add_all([alert1, alert2])
            db.session.flush()
            if admin:
                db.session.add(Notification(
                    user_id=admin.id, sos_alert_id=alert1.id, channel="in_app",
                    recipient="", subject=f"SOS {alert1.incident_id}",
                    message="Demo SOS alert raised by Priya Nair. Assign a rescue team from Incident Management.",
                    status="Sent", sent_at=utcnow(),
                ))
            db.session.add(IncidentReport(
                sos_alert_id=alert2.id, created_by_id=admin.id if admin else None,
                report_code=IncidentReport.generate_report_code(),
                title="Station approach safety incident",
                summary="Tourist reported feeling unsafe near the station approach area.",
                findings="Escorted to accommodation; area advised as medium risk in sample zones.",
                status="Final",
            ))
            counts["alerts"] += 2

        if not ChatHistory.query.filter_by(user_id=primary.id).first():
            db.session.add(ChatHistory(
                user_id=primary.id, message="What should I do during an emergency?",
                response="Call 112 (India) immediately if you are in danger, then use the SOS button to record your location.",
                intent="emergency", language="en",
            ))
            counts["chat"] += 1

    # --- Safe zones (sample facilities around Jaipur) -----------------------
    safe_definitions = [
        ("SMS Hospital (sample entry)", "hospital", 26.9190, 75.7850,
         "Sample hospital location for demonstration only", 900, "", "24x7 (verify)"),
        ("Central Police Station (sample entry)", "police", 26.9080, 75.7900,
         "Sample police assistance point for demonstration only", 1200, "", "24x7 (verify)"),
        ("Tourist Assistance Centre (sample entry)", "tourist_assistance", 26.9140, 75.7930,
         "Sample help desk — verify before use", 700, "", "09:00–18:00 (verify)"),
        ("City Park Safe Meeting Point", "safe_area", 26.9050, 75.7820,
         "Well-lit public place suggested as a safe meeting point", 600, "", "Public area"),
        ("Community Health Centre (sample entry)", "clinic", 26.9250, 75.8000,
         "Sample clinic location — verify locally", 800, "", "08:00–20:00 (verify)"),
    ]
    for name, category, lat, lng, desc, radius, phone, hours in safe_definitions:
        if not SafeZone.query.filter_by(name=name).first():
            db.session.add(SafeZone(
                name=name, description=desc, category=category, latitude=lat, longitude=lng,
                radius_m=radius, address="Jaipur, Rajasthan (sample)", contact_phone=phone,
                opening_hours=hours, source=SOURCE, verified_on=date(2026, 1, 15),
                created_by_id=admin.id if admin else None,
            ))
            counts["safe_zones"] += 1

    # --- Risk zones ---------------------------------------------------------
    risk_definitions = [
        ("Hawa Mahal Crowded Lane", "High", 26.9239, 75.8267, 450, 12,
         "Very crowded during daytime; watch for pickpockets and keep valuables secure.", False),
        ("Old City Narrow Streets", "Medium", 26.9180, 75.8220, 700, 6,
         "Narrow lanes can be confusing; travel in groups and use mapped landmarks.", False),
        ("Railway Station Approach", "Medium", 26.9110, 75.7910, 550, 9,
         "High footfall; use official taxis and ignore unsolicited guides.", False),
        ("Outskirts Isolated Road", "High", 26.8800, 75.7600, 900, 4,
         "Poor lighting and low footfall at night; avoid after dark.", False),
        ("Restricted Construction & Cliff Zone (sample)", "High", 26.9350, 75.8150, 500, 5,
         "Restricted entry zone for demonstration — leave immediately if entered.", True),
    ]
    for name, level, lat, lng, radius, incidents, advice, restricted in risk_definitions:
        if not RiskZone.query.filter_by(name=name).first():
            db.session.add(RiskZone(
                name=name, risk_level=level, latitude=lat, longitude=lng, radius_m=radius,
                incident_count=incidents, description="Sample risk zone for demonstration.",
                advice=advice, source=SOURCE, verified_on=date(2026, 1, 15),
                is_restricted=restricted,
            ))
            counts["risk_zones"] += 1

    db.session.commit()
    return counts


if __name__ == "__main__":
    app = create_app(os.environ.get("FLASK_CONFIG", "development"))
    with app.app_context():
        db.create_all()
        demo = os.environ.get("SEED_DEMO_USERS", "false").strip().lower() in ("1", "true", "yes")
        result = seed_database(include_demo_users=demo)
        print("Data seeded:", result)
        if demo:
            print("WARNING: demo accounts created (SEED_DEMO_USERS=true).")
        else:
            print("No demo accounts created. Create your own with: python scripts/create_user.py")
