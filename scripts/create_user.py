"""Create a real (non-demo) account with a chosen role.

The self-service registration page only creates tourist accounts. Use this
script to create administrator or rescue accounts, or any account you prefer.

Examples (password is always prompted securely — it is never a CLI argument):

    python scripts/create_user.py
    python scripts/create_user.py --role admin --username myadmin \
        --email me@example.com --full-name "My Name" --phone "+919876543210"
    python scripts/create_user.py --role rescue --team-code TEAM-A --username responder
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from email_validator import EmailNotValidError, validate_email  # noqa: E402

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import RescueTeam, Role, User  # noqa: E402
from app.utils import audit  # noqa: E402

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-()]{6,19}$")
LANGUAGES = ("en", "hi", "ta", "te", "bn")


def _prompt(label: str, default: str = "", required: bool = True) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        value = input(f"{label}{suffix}: ").strip() or default
        if not required or value:
            return value
        print("  This field is required.")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create a real TouristSafe AI account.")
    parser.add_argument("--role", choices=[r.value for r in Role], default=Role.TOURIST.value)
    parser.add_argument("--username")
    parser.add_argument("--email")
    parser.add_argument("--full-name")
    parser.add_argument("--phone")
    parser.add_argument("--nationality", default="")
    parser.add_argument("--blood-group", default="")
    parser.add_argument("--address", default="")
    parser.add_argument("--language", default="en", choices=LANGUAGES)
    parser.add_argument("--team-code", help="For rescue accounts: existing rescue team code.")
    parser.add_argument("--team-id", type=int, help="For rescue accounts: existing rescue team ID.")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    print("\n=== Create a real TouristSafe AI account ===\n")

    username = (args.username or _prompt("Username (3-64 letters, digits, . _ -)")).strip().lower()
    if not USERNAME_RE.fullmatch(username):
        print("ERROR: Username must be 3-64 characters: letters, digits, dot, underscore or hyphen.")
        return 1

    email = (args.email or _prompt("Email address")).strip().lower()
    try:
        email = validate_email(email, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        print(f"ERROR: Invalid email address: {exc}")
        return 1

    full_name = (args.full_name or _prompt("Full name")).strip()
    if len(full_name) < 2:
        print("ERROR: Full name must be at least 2 characters.")
        return 1

    phone = (args.phone or _prompt("Mobile number")).strip()
    if not PHONE_RE.fullmatch(phone):
        print("ERROR: Enter a valid phone number (7-20 digits, optional + and separators).")
        return 1

    role = args.role
    if role == Role.RESCUE.value:
        team_code = (args.team_code or "").strip().upper()
        team_id = args.team_id
        if not team_code and not team_id:
            team_code = _prompt("Rescue team code (e.g. TEAM-A)")

    password = getpass.getpass("Password (minimum 8 characters, hidden input): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        print("ERROR: Passwords do not match.")
        return 1
    if len(password) < 8 or len(password) > 128:
        print("ERROR: Password must be between 8 and 128 characters.")
        return 1

    app = create_app(os.environ.get("FLASK_CONFIG", "development"))
    with app.app_context():
        db.create_all()
        if User.query.filter_by(username=username).first():
            print(f"ERROR: Username '{username}' is already taken.")
            return 1
        if User.query.filter_by(email=email).first():
            print(f"ERROR: Email '{email}' is already registered.")
            return 1

        team = None
        if role == Role.RESCUE.value:
            if team_id:
                team = db.session.get(RescueTeam, team_id)
            else:
                team = RescueTeam.query.filter_by(team_code=team_code).first()
            if not team:
                print("ERROR: That rescue team does not exist. Create it first from Admin > Teams.")
                return 1

        user = User(
            username=username, email=email, full_name=full_name, phone=phone,
            role=role, nationality=(args.nationality or "").strip(),
            blood_group=(args.blood_group or "").strip(), address=(args.address or "").strip(),
            preferred_language=args.language, team_id=team.id if team else None,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        db.session.add(audit(
            "real_user_created_cli", "user", user.id,
            f"role={role}" + (f"; team={team.team_code}" if team else ""),
        ))
        db.session.commit()
        print(f"\nCreated {role} account: {username} ({email})")
        if team:
            print(f"Linked to rescue team: {team.name} ({team.team_code})")
        print("Log in at http://127.0.0.1:5000/login\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
