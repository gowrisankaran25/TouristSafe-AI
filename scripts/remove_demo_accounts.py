"""Permanently remove the seeded demo accounts and all their related data.

Only the exact users created by ``scripts/seed_data.py`` are removed. Accounts
you created yourself are never touched. Sample zones and rescue teams remain.

Examples:
    python scripts/remove_demo_accounts.py          # asks for confirmation
    python scripts/remove_demo_accounts.py --yes    # non-interactive
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import (  # noqa: E402
    ChatHistory, EmergencyContact, LocationHistory, Notification, SOSAlert, User,
)

DEMO_EMAILS = {
    "admin@touristsafe.ai", "tourist@touristsafe.ai", "priya@touristsafe.ai",
    "rahul@touristsafe.ai", "rescue@touristsafe.ai",
}


def main() -> int:
    yes = "--yes" in sys.argv[1:]
    app = create_app(os.environ.get("FLASK_CONFIG", "development"))
    with app.app_context():
        db.create_all()
        users = User.query.filter(User.email.in_(DEMO_EMAILS)).all()
        if not users:
            print("No demo accounts found — nothing to remove.")
            return 0

        ids = [u.id for u in users]
        counts = {
            "users": len(users),
            "contacts": EmergencyContact.query.filter(EmergencyContact.user_id.in_(ids)).count(),
            "locations": LocationHistory.query.filter(LocationHistory.user_id.in_(ids)).count(),
            "alerts": SOSAlert.query.filter(SOSAlert.user_id.in_(ids)).count(),
            "notifications": Notification.query.filter(Notification.user_id.in_(ids)).count(),
            "chats": ChatHistory.query.filter(ChatHistory.user_id.in_(ids)).count(),
        }
        print("\nDemo accounts found:")
        for user in users:
            print(f"  - {user.username} ({user.email}) [{user.role}]")
        print("\nRelated data that will be deleted with them:")
        for key, value in counts.items():
            print(f"  {key:14} {value}")
        print("\nSample zones and rescue teams will be kept.\n")

        if not yes:
            answer = input("Type 'yes' to permanently delete these accounts: ").strip().lower()
            if answer != "yes":
                print("Cancelled — no changes made.")
                return 0

        for user in users:
            db.session.delete(user)
        db.session.commit()
        print("Demo accounts removed. Create your own account with:")
        print("  python scripts/create_user.py\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
