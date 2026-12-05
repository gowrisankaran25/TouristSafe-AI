"""Landing page, registration, login/logout and profile management."""
from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func

from ..extensions import csrf, db
from ..models import AuditLog, Role, SafeZone, SOSAlert, User, utcnow
from ..security import api_auth_required, rate_limit
from ..utils import audit, flash_form_errors
from .forms import ChangePasswordForm, LoginForm, ProfileForm, RegistrationForm

auth_bp = Blueprint("auth", __name__)

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15


def _home_for(role: str) -> str:
    if role == Role.ADMIN.value:
        return "admin.dashboard"
    if role == Role.RESCUE.value:
        return "rescue.dashboard"
    return "tourist.dashboard"


@auth_bp.route("/")
def index():
    stats = {
        "tourists": User.query.filter_by(role=Role.TOURIST.value).count(),
        "safe_zones": SafeZone.query.filter_by(is_active=True).count(),
        "alerts": SOSAlert.query.count(),
    }
    return render_template("landing.html", stats=stats)


@auth_bp.route("/register", methods=["GET", "POST"])
@rate_limit(limit=20, scope="auth_register")
def register():
    if current_user.is_authenticated:
        return redirect(url_for(_home_for(current_user.role)))
    qr_ref = (request.args.get("qr") or request.form.get("qr_ref") or "").strip()[:64]
    form = RegistrationForm()
    if form.validate_on_submit():
        user = User(
            username=form.username.data.strip().lower(),
            email=form.email.data.strip().lower(),
            full_name=form.full_name.data.strip(),
            phone=form.phone.data.strip(),
            blood_group=form.blood_group.data or "",
            preferred_language=form.preferred_language.data or "en",
            role=Role.TOURIST.value,
        )
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.flush()
        user.ensure_tourist_profile(registered_via_qr=qr_ref)
        audit(
            "user_registered",
            "user",
            user.username,
            f"New tourist account created (qr_ref={qr_ref or 'direct'})",
            actor_id=user.id,
        )
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash("Registration failed. Please try a different username or email.", "danger")
            return render_template("auth/register.html", form=form, qr_ref=qr_ref)
        flash("Welcome to TouristSafe AI! Your Digital Safety ID is ready.", "success")
        login_user(user, remember=True)
        return redirect(url_for("tourist.dashboard"))
    if request.method == "POST":
        flash_form_errors(form)
    return render_template("auth/register.html", form=form, qr_ref=qr_ref)


@auth_bp.route("/login", methods=["GET", "POST"])
@rate_limit(limit=20, scope="auth_login")
def login():
    if current_user.is_authenticated:
        return redirect(url_for(_home_for(current_user.role)))
    form = LoginForm()
    if form.validate_on_submit():
        identity = form.identity.data.strip().lower()
        user = User.query.filter((func.lower(User.username) == identity) | (func.lower(User.email) == identity)).first()
        now = utcnow()
        if user and user.locked_until and user.locked_until > now.replace(tzinfo=user.locked_until.tzinfo or None):
            flash("Account temporarily locked after too many failed attempts. Try again in 15 minutes.", "danger")
            return render_template("auth/login.html", form=form)
        if user and user.is_active and user.check_password(form.password.data):
            user.failed_logins = 0
            user.locked_until = None
            db.session.add(audit("login_success", "user", user.username, "Successful sign-in", actor_id=user.id))
            db.session.commit()
            login_user(user, remember=bool(form.remember.data))
            next_page = request.args.get("next")
            if next_page and next_page.startswith("/") and not next_page.startswith("//"):
                return redirect(next_page)
            return redirect(url_for(_home_for(user.role)))
        if user:
            user.failed_logins = (user.failed_logins or 0) + 1
            if user.failed_logins >= MAX_FAILED_LOGINS:
                user.locked_until = utcnow() + timedelta(minutes=LOCK_MINUTES)
                user.failed_logins = 0
                db.session.add(audit("account_locked", "user", user.username, "Too many failed logins", actor_id=user.id))
            db.session.commit()
        flash("Invalid username/email or password.", "danger")
    elif request.method == "POST":
        flash_form_errors(form)
    return render_template("auth/login.html", form=form)


@auth_bp.route("/logout")
@login_required
def logout():
    db.session.add(audit("logout", "user", current_user.username, "User signed out"))
    db.session.commit()
    logout_user()
    flash("You have been logged out safely.", "info")
    return redirect(url_for("auth.index"))


@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    form = ProfileForm(obj=current_user)
    password_form = ChangePasswordForm()
    if form.validate_on_submit() and "profile_submit" in request.form:
        current_user.username = form.username.data.strip().lower()
        current_user.email = form.email.data.strip().lower()
        current_user.full_name = form.full_name.data.strip()
        current_user.phone = form.phone.data.strip()
        current_user.nationality = form.nationality.data.strip()
        current_user.blood_group = form.blood_group.data or ""
        current_user.address = form.address.data.strip()
        current_user.medical_notes = form.medical_notes.data.strip()
        current_user.preferred_language = form.preferred_language.data
        db.session.add(audit("profile_updated", "user", current_user.id, "Profile information updated"))
        db.session.commit()
        flash("Profile updated successfully.", "success")
        return redirect(url_for("auth.profile"))
    if password_form.validate_on_submit() and "password_submit" in request.form:
        current_user.set_password(password_form.new_password.data)
        db.session.add(audit("password_changed", "user", current_user.id, "Password changed"))
        db.session.commit()
        flash("Password changed successfully.", "success")
        return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html", form=form, password_form=password_form)


@auth_bp.route("/profile/api-token", methods=["POST"])
@login_required
def manage_api_token():
    action = request.form.get("action", "generate")
    if action == "revoke":
        current_user.revoke_api_token()
        db.session.add(audit("api_token_revoked", "user", current_user.id, "API token revoked"))
        db.session.commit()
        flash("API token revoked.", "info")
    else:
        raw_token = current_user.generate_api_token()
        db.session.add(audit("api_token_issued", "user", current_user.id, f"Prefix={current_user.api_token_prefix}"))
        db.session.commit()
        flash(f"New API token generated (copy now, shown once): {raw_token}", "success")
    return redirect(url_for("auth.profile"))


@auth_bp.route("/api/auth/token", methods=["POST"])
@csrf.exempt
@rate_limit(limit=15, scope="api_token")
def api_issue_token():
    """Issue a Bearer API token given valid username/email + password JSON credentials."""
    data = request.get_json(silent=True) or {}
    identity = (data.get("identity") or data.get("username") or "").strip().lower()
    password = data.get("password") or ""
    if not identity or not password:
        return jsonify({"error": "identity and password are required"}), 400
    user = User.query.filter(
        (func.lower(User.username) == identity) | (func.lower(User.email) == identity)
    ).first()
    if not user or not user.is_active or not user.check_password(password):
        return jsonify({"error": "Invalid credentials"}), 401
    raw_token = user.generate_api_token()
    db.session.add(audit("api_token_issued_via_api", "user", user.id, f"Prefix={user.api_token_prefix}", actor_id=user.id))
    db.session.commit()
    return jsonify({
        "token": raw_token,
        "token_type": "Bearer",
        "prefix": user.api_token_prefix,
        "role": user.role,
        "user_id": user.id,
    })


@auth_bp.route("/api/auth/me")
@api_auth_required()
def api_me():
    return jsonify({
        "id": current_user.id,
        "username": current_user.username,
        "role": current_user.role,
        "display_name": current_user.display_name,
        "location_sharing": current_user.location_sharing,
    })
