"""Render every major page with a real client and report HTTP status codes."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from scripts.seed_data import seed_database  # noqa: E402

PAGES = {
    "tourist": [
        "/", "/tourist/dashboard", "/tourist/contacts", "/tourist/map", "/tourist/sos",
        "/tourist/risk", "/tourist/ai-suite", "/tourist/safety-id", "/tourist/offline-assist",
        "/tourist/chatbot", "/tourist/alerts", "/tourist/notifications",
        "/profile", "/api/zones.json", "/api/tourist/heatmap.json", "/api/risk/predict",
    ],
    "admin": [
        "/admin/dashboard", "/admin/tourists", "/admin/incidents", "/admin/zones",
        "/admin/teams", "/admin/analytics", "/admin/analytics/export", "/admin/reports",
        "/admin/notifications", "/admin/audit-logs", "/admin/qr-kiosk",
        "/admin/zones/safe/new", "/admin/zones/risk/new", "/admin/teams/new", "/profile",
    ],
    "rescue": ["/rescue/dashboard", "/profile"],
}

CREDENTIALS = {
    "tourist": ("tourist", "Tourist@123"),
    "admin": ("admin", "Admin@123"),
    "rescue": ("rescue", "Rescue@123"),
}

if __name__ == "__main__":
    app = create_app("testing")
    failures = []
    with app.app_context():
        db.create_all()
        seed_database(include_demo_users=True)
        client = app.test_client()
        for role, pages in PAGES.items():
            client.get("/logout")
            username, password = CREDENTIALS[role]
            response = client.post("/login", data={"identity": username, "password": password})
            print(f"[{role}] login -> {response.status_code}")
            for page in pages:
                if page.endswith("/predict"):
                    response = client.post(page, json={"latitude": 26.9124, "longitude": 75.7873})
                else:
                    response = client.get(page)
                flag = "OK" if response.status_code in (200, 302) else "FAIL"
                if flag == "FAIL":
                    failures.append((role, page, response.status_code))
                print(f"  {flag} {response.status_code:3} {page}")
    print("\nFailures:", failures or "none")
    sys.exit(1 if failures else 0)
