"""Database models for TouristSafe AI.

Ten core tables (plus an audit log required by the security specification) with
primary keys, foreign keys, constraints, relationships and UTC timestamps.
"""
from __future__ import annotations

import enum
import hashlib
import re
import secrets
import uuid
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db

PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-()]{6,19}$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    TOURIST = "tourist"
    ADMIN = "admin"
    RESCUE = "rescue"

    @classmethod
    def choices(cls):
        return [r.value for r in cls]


class SOSStatus(str, enum.Enum):
    PENDING = "Pending"
    ACKNOWLEDGED = "Acknowledged"
    ASSIGNED = "Assigned"
    IN_PROGRESS = "In Progress"
    RESOLVED = "Resolved"

    @classmethod
    def choices(cls):
        return [s.value for s in cls]


class NotificationChannel(str, enum.Enum):
    IN_APP = "in_app"
    EMAIL = "email"
    SMS = "sms"
    PUSH = "push"

    @classmethod
    def choices(cls):
        return [c.value for c in cls]


class TimestampMixin:
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    updated_at = db.Column(
        db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=Role.TOURIST.value, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    # Profile
    full_name = db.Column(db.String(120), nullable=False, default="")
    phone = db.Column(db.String(32), nullable=False, default="")
    nationality = db.Column(db.String(80), nullable=False, default="")
    blood_group = db.Column(db.String(8), nullable=False, default="")
    address = db.Column(db.String(255), nullable=False, default="")
    medical_notes = db.Column(db.Text, nullable=False, default="")
    preferred_language = db.Column(db.String(16), nullable=False, default="en")

    # Explicit, revocable consent for location sharing
    location_sharing = db.Column(db.Boolean, nullable=False, default=False)
    last_latitude = db.Column(db.Float)
    last_longitude = db.Column(db.Float)
    last_location_accuracy = db.Column(db.Float)
    last_location_at = db.Column(db.DateTime(timezone=True))

    # Lightweight brute-force protection
    failed_logins = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime(timezone=True))

    # A rescue user (role=rescue) optionally belongs to a team.
    team_id = db.Column(db.Integer, db.ForeignKey("rescue_teams.id", ondelete="SET NULL"), nullable=True)

    # Push & API token authentication
    fcm_token = db.Column(db.String(255), nullable=True)
    api_token_hash = db.Column(db.String(128), nullable=True, index=True)
    api_token_prefix = db.Column(db.String(16), nullable=True)

    # Relationships
    emergency_contacts = db.relationship(
        "EmergencyContact", backref="owner", lazy=True, cascade="all, delete-orphan"
    )
    location_history = db.relationship(
        "LocationHistory", backref="owner", lazy=True, cascade="all, delete-orphan"
    )
    sos_alerts = db.relationship(
        "SOSAlert", backref="tourist", lazy=True, foreign_keys="SOSAlert.user_id",
        cascade="all, delete-orphan",
    )
    assigned_alerts = db.relationship(
        "SOSAlert", lazy=True, foreign_keys="SOSAlert.assigned_by_id", backref="assigner"
    )
    notifications = db.relationship(
        "Notification", backref="owner_user", lazy=True, cascade="all, delete-orphan"
    )
    chat_history = db.relationship(
        "ChatHistory", backref="owner", lazy=True, cascade="all, delete-orphan"
    )
    reports = db.relationship(
        "IncidentReport", backref="author", lazy=True, foreign_keys="IncidentReport.created_by_id"
    )
    audit_logs = db.relationship(
        "AuditLog", backref="actor", lazy=True, foreign_keys="AuditLog.actor_id"
    )
    managed_zones = db.relationship("SafeZone", backref="creator", lazy=True, foreign_keys="SafeZone.created_by_id")
    tourist_profile = db.relationship(
        "TouristProfile", backref="user", uselist=False, lazy=True, cascade="all, delete-orphan"
    )
    safety_scores = db.relationship(
        "TouristSafetyScore", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    ai_predictions = db.relationship(
        "AIPrediction", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    geofence_events = db.relationship(
        "GeofenceEvent", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    uploaded_evidence = db.relationship(
        "EmergencyEvidence", backref="uploader", lazy=True, foreign_keys="EmergencyEvidence.uploaded_by_id"
    )

    __table_args__ = (
        db.CheckConstraint("role IN ('tourist', 'admin', 'rescue')", name="ck_users_role"),
        db.CheckConstraint(
            "last_latitude IS NULL OR (last_latitude BETWEEN -90 AND 90)", name="ck_users_lat"
        ),
        db.CheckConstraint(
            "last_longitude IS NULL OR (last_longitude BETWEEN -180 AND 180)", name="ck_users_lng"
        ),
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password, method="scrypt")

    def check_password(self, password: str) -> bool:
        try:
            return check_password_hash(self.password_hash, password)
        except (ValueError, TypeError):
            return False

    @property
    def is_tourist(self) -> bool:
        return self.role == Role.TOURIST.value

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN.value

    @property
    def is_rescue(self) -> bool:
        return self.role == Role.RESCUE.value

    @property
    def display_name(self) -> str:
        return self.full_name or self.username

    @property
    def has_location(self) -> bool:
        return self.last_latitude is not None and self.last_longitude is not None

    def generate_api_token(self) -> str:
        """Issue a fresh API bearer token and store only its SHA-256 hash."""
        raw = "tsafe_" + secrets.token_urlsafe(32)
        self.api_token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        self.api_token_prefix = raw[:14]
        return raw

    def revoke_api_token(self) -> None:
        self.api_token_hash = None
        self.api_token_prefix = None

    @classmethod
    def find_by_api_token(cls, raw_token: str):
        if not raw_token or not raw_token.startswith("tsafe_"):
            return None
        digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        return cls.query.filter_by(api_token_hash=digest, is_active=True).first()

    def ensure_tourist_profile(self, registered_via_qr: str = ""):
        """Return existing TouristProfile or create one lazily for tourist users."""
        if self.tourist_profile:
            return self.tourist_profile
        profile = TouristProfile(
            user_id=self.id,
            digital_safety_id="TSID-" + uuid.uuid4().hex[:8].upper(),
            qr_token=secrets.token_hex(16),
            family_share_token=secrets.token_urlsafe(18),
            home_country=self.nationality or "",
            registered_via_qr=registered_via_qr or "",
        )
        db.session.add(profile)
        return profile

    def __repr__(self):  # pragma: no cover - debugging helper
        return f"<User {self.username} ({self.role})>"


class EmergencyContact(TimestampMixin, db.Model):
    __tablename__ = "emergency_contacts"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(32), nullable=False)
    relationship = db.Column(db.String(60), nullable=False, default="Family")
    is_primary = db.Column(db.Boolean, nullable=False, default=False)
    notify_by_email = db.Column(db.Boolean, nullable=False, default=False)
    email = db.Column(db.String(120), nullable=False, default="")

    __table_args__ = (
        db.UniqueConstraint("user_id", "phone", name="uq_contact_user_phone"),
    )

    @staticmethod
    def valid_phone(value: str) -> bool:
        return bool(PHONE_RE.fullmatch((value or "").strip()))

    def __repr__(self):  # pragma: no cover
        return f"<EmergencyContact {self.name}>"


class LocationHistory(db.Model):
    __tablename__ = "location_history"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    accuracy = db.Column(db.Float, nullable=True)
    source = db.Column(db.String(20), nullable=False, default="gps")
    recorded_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    __table_args__ = (
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_location_lat"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_location_lng"),
        db.Index("ix_location_user_time", "user_id", "recorded_at"),
    )

    def __repr__(self):  # pragma: no cover
        return f"<LocationHistory user={self.user_id} at {self.recorded_at}>"


class SOSAlert(TimestampMixin, db.Model):
    __tablename__ = "sos_alerts"

    id = db.Column(db.Integer, primary_key=True)
    incident_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    accuracy = db.Column(db.Float, nullable=True)
    status = db.Column(db.String(24), nullable=False, default=SOSStatus.PENDING.value, index=True)
    description = db.Column(db.Text, nullable=False, default="")
    address_hint = db.Column(db.String(255), nullable=False, default="")

    reported_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    acknowledged_at = db.Column(db.DateTime(timezone=True))
    assigned_at = db.Column(db.DateTime(timezone=True))
    resolved_at = db.Column(db.DateTime(timezone=True))

    rescue_team_id = db.Column(
        db.Integer, db.ForeignKey("rescue_teams.id", ondelete="SET NULL"), nullable=True
    )
    assigned_by_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_notes = db.Column(db.Text, nullable=False, default="")
    risk_category_at_alert = db.Column(db.String(16), nullable=False, default="Unknown")

    # Advanced Emergency Response fields
    emergency_category = db.Column(db.String(32), nullable=False, default="general", index=True)
    severity_level = db.Column(db.String(16), nullable=False, default="High", index=True)
    trigger_source = db.Column(db.String(24), nullable=False, default="manual")
    escalated = db.Column(db.Boolean, nullable=False, default=False, index=True)
    escalated_at = db.Column(db.DateTime(timezone=True), nullable=True)
    escalation_level = db.Column(db.Integer, nullable=False, default=0)
    offline_queued_at = db.Column(db.DateTime(timezone=True), nullable=True)
    client_event_id = db.Column(db.String(64), unique=True, nullable=True, index=True)

    rescue_team = db.relationship("RescueTeam", backref="alerts", lazy=True, foreign_keys=[rescue_team_id])
    notifications = db.relationship(
        "Notification", backref="alert", lazy=True, cascade="all, delete-orphan"
    )
    reports = db.relationship("IncidentReport", backref="alert", lazy=True, cascade="all, delete-orphan")
    evidence_items = db.relationship(
        "EmergencyEvidence", backref="alert", lazy=True, cascade="all, delete-orphan"
    )
    assignments = db.relationship(
        "RescueAssignment", backref="alert", lazy=True, cascade="all, delete-orphan"
    )

    __table_args__ = (
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_sos_lat"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_sos_lng"),
        db.CheckConstraint(
            "status IN ('Pending', 'Acknowledged', 'Assigned', 'In Progress', 'Resolved')",
            name="ck_sos_status",
        ),
    )

    @staticmethod
    def generate_incident_id() -> str:
        return "TSA-" + utcnow().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6].upper()

    @property
    def is_active(self) -> bool:
        return self.status != SOSStatus.RESOLVED.value

    def can_transition_to(self, target: str) -> bool:
        return target in SOSStatus.choices() and (
            target == self.status or SOSStatus.choices().index(target) > SOSStatus.choices().index(self.status)
        )

    def map_url(self) -> str:
        return f"https://www.openstreetmap.org/?mlat={self.latitude}&mlon={self.longitude}#map=17/{self.latitude}/{self.longitude}"

    def __repr__(self):  # pragma: no cover
        return f"<SOSAlert {self.incident_id} {self.status}>"


class _ZoneMixin:
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, index=True)
    description = db.Column(db.Text, nullable=False, default="")
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    radius_m = db.Column(db.Integer, nullable=False, default=500)
    address = db.Column(db.String(255), nullable=False, default="")
    category = db.Column(db.String(40), nullable=False, default="general")
    source = db.Column(db.String(255), nullable=False, default="Sample demonstration data")
    verified_on = db.Column(db.Date, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)


class SafeZone(_ZoneMixin, db.Model):
    __tablename__ = "safe_zones"

    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    contact_phone = db.Column(db.String(32), nullable=False, default="")
    opening_hours = db.Column(db.String(80), nullable=False, default="")

    __table_args__ = (
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_safe_lat"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_safe_lng"),
        db.CheckConstraint("radius_m > 0", name="ck_safe_radius"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "lat": self.latitude, "lng": self.longitude, "radius": self.radius_m,
            "category": self.category, "address": self.address,
            "source": self.source,
            "verified_on": self.verified_on.isoformat() if self.verified_on else "Not verified",
            "phone": self.contact_phone, "hours": self.opening_hours,
        }

    def __repr__(self):  # pragma: no cover
        return f"<SafeZone {self.name}>"


class RiskZone(_ZoneMixin, db.Model):
    __tablename__ = "risk_zones"

    risk_level = db.Column(db.String(16), nullable=False, default="Medium")
    incident_count = db.Column(db.Integer, nullable=False, default=0)
    advice = db.Column(db.Text, nullable=False, default="Stay alert and avoid isolated areas.")
    is_restricted = db.Column(db.Boolean, nullable=False, default=False, index=True)

    __table_args__ = (
        db.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_risk_lat"),
        db.CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_risk_lng"),
        db.CheckConstraint("radius_m > 0", name="ck_risk_radius"),
        db.CheckConstraint("risk_level IN ('Low', 'Medium', 'High')", name="ck_risk_level"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "lat": self.latitude, "lng": self.longitude, "radius": self.radius_m,
            "level": self.risk_level, "incidents": self.incident_count,
            "advice": self.advice, "source": self.source,
            "is_restricted": bool(self.is_restricted),
            "verified_on": self.verified_on.isoformat() if self.verified_on else "Not verified",
        }

    def __repr__(self):  # pragma: no cover
        return f"<RiskZone {self.name}>"


class RescueTeam(TimestampMixin, db.Model):
    __tablename__ = "rescue_teams"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False, index=True)
    team_code = db.Column(db.String(24), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(32), nullable=False, default="")
    email = db.Column(db.String(120), nullable=False, default="")
    base_location = db.Column(db.String(120), nullable=False, default="")
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    current_latitude = db.Column(db.Float, nullable=True)
    current_longitude = db.Column(db.Float, nullable=True)
    last_location_at = db.Column(db.DateTime(timezone=True), nullable=True)
    availability = db.Column(db.String(20), nullable=False, default="Available")
    members_count = db.Column(db.Integer, nullable=False, default=2)
    notes = db.Column(db.Text, nullable=False, default="")

    rescue_users = db.relationship("User", backref="team", lazy=True, foreign_keys="User.team_id")
    assignments = db.relationship("RescueAssignment", backref="rescue_team", lazy=True, cascade="all, delete-orphan")

    __table_args__ = (
        db.CheckConstraint("availability IN ('Available', 'Busy', 'Offline')", name="ck_team_availability"),
        db.CheckConstraint("members_count >= 1", name="ck_team_members"),
    )

    @property
    def active_alerts_count(self) -> int:
        return sum(1 for alert in self.alerts if alert.is_active)

    def __repr__(self):  # pragma: no cover
        return f"<RescueTeam {self.team_code}>"


class IncidentReport(TimestampMixin, db.Model):
    __tablename__ = "incident_reports"

    id = db.Column(db.Integer, primary_key=True)
    sos_alert_id = db.Column(db.Integer, db.ForeignKey("sos_alerts.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title = db.Column(db.String(160), nullable=False)
    summary = db.Column(db.Text, nullable=False, default="")
    findings = db.Column(db.Text, nullable=False, default="")
    status = db.Column(db.String(24), nullable=False, default="Draft")
    report_code = db.Column(db.String(32), unique=True, nullable=False, index=True)

    __table_args__ = (
        db.CheckConstraint("status IN ('Draft', 'Final')", name="ck_report_status"),
    )

    @staticmethod
    def generate_report_code() -> str:
        return "RPT-" + utcnow().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6].upper()

    def __repr__(self):  # pragma: no cover
        return f"<IncidentReport {self.report_code}>"


class Notification(TimestampMixin, db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    sos_alert_id = db.Column(db.Integer, db.ForeignKey("sos_alerts.id", ondelete="CASCADE"), nullable=True, index=True)
    channel = db.Column(db.String(16), nullable=False, default=NotificationChannel.IN_APP.value)
    recipient = db.Column(db.String(160), nullable=False, default="")
    subject = db.Column(db.String(200), nullable=False, default="")
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Queued", index=True)
    provider_detail = db.Column(db.String(255), nullable=False, default="")
    sent_at = db.Column(db.DateTime(timezone=True))
    retry_count = db.Column(db.Integer, nullable=False, default=0)
    max_retries = db.Column(db.Integer, nullable=False, default=3)
    next_retry_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_error = db.Column(db.String(255), nullable=False, default="")
    is_read = db.Column(db.Boolean, nullable=False, default=False)

    __table_args__ = (
        db.CheckConstraint(
            "channel IN ('in_app', 'email', 'sms', 'push')", name="ck_notification_channel"
        ),
        db.CheckConstraint("status IN ('Queued', 'Sent', 'Failed', 'Skipped')", name="ck_notification_status"),
    )

    def __repr__(self):  # pragma: no cover
        return f"<Notification {self.channel} to {self.recipient}>"


class ChatHistory(TimestampMixin, db.Model):
    __tablename__ = "chat_history"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    message = db.Column(db.Text, nullable=False)
    response = db.Column(db.Text, nullable=False)
    intent = db.Column(db.String(60), nullable=False, default="general")
    language = db.Column(db.String(16), nullable=False, default="en")
    helpful = db.Column(db.Boolean, nullable=True)

    def __repr__(self):  # pragma: no cover
        return f"<ChatHistory user={self.user_id} intent={self.intent}>"


class AuditLog(db.Model):
    """Append-only record of sensitive actions (SOS, location, assignments)."""

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action = db.Column(db.String(80), nullable=False, index=True)
    entity_type = db.Column(db.String(40), nullable=False, default="")
    entity_id = db.Column(db.String(40), nullable=False, default="")
    details = db.Column(db.Text, nullable=False, default="")
    ip_address = db.Column(db.String(64), nullable=False, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    @classmethod
    def record(cls, action, entity_type="", entity_id="", details="", actor_id=None, ip_address=""):
        entry = cls(
            action=action, entity_type=entity_type, entity_id=str(entity_id),
            details=details, actor_id=actor_id, ip_address=ip_address or "",
        )
        db.session.add(entry)
        return entry

    def __repr__(self):  # pragma: no cover
        return f"<AuditLog {self.action} by {self.actor_id}>"


class TouristProfile(TimestampMixin, db.Model):
    """Extended tourist safety ID, medical card, solo/women mode and family sharing."""

    __tablename__ = "tourist_profiles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    digital_safety_id = db.Column(db.String(24), unique=True, nullable=False, index=True)
    qr_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    solo_traveler_mode = db.Column(db.Boolean, nullable=False, default=False)
    women_safety_mode = db.Column(db.Boolean, nullable=False, default=False)
    allergies = db.Column(db.Text, nullable=False, default="")
    medications = db.Column(db.Text, nullable=False, default="")
    emergency_conditions = db.Column(db.Text, nullable=False, default="")
    passport_hint = db.Column(db.String(64), nullable=False, default="")
    home_country = db.Column(db.String(80), nullable=False, default="")
    insurance_info = db.Column(db.String(160), nullable=False, default="")
    family_share_enabled = db.Column(db.Boolean, nullable=False, default=False)
    family_share_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    check_in_interval_min = db.Column(db.Integer, nullable=False, default=30)
    last_check_in_at = db.Column(db.DateTime(timezone=True), nullable=True)
    registered_via_qr = db.Column(db.String(64), nullable=False, default="")

    def __repr__(self):  # pragma: no cover
        return f"<TouristProfile {self.digital_safety_id}>"


class TouristSafetyScore(db.Model):
    """Historical predictive tourist safety scores (0 = unsafe, 100 = safest)."""

    __tablename__ = "tourist_safety_scores"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    score = db.Column(db.Float, nullable=False)
    risk_level = db.Column(db.String(16), nullable=False, default="Low", index=True)
    confidence = db.Column(db.Float, nullable=False, default=0.75)
    components_json = db.Column(db.Text, nullable=False, default="{}")
    data_origin = db.Column(db.String(32), nullable=False, default="demo_synthetic")
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    calculated_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    __table_args__ = (
        db.CheckConstraint("score >= 0 AND score <= 100", name="ck_safety_score_range"),
        db.CheckConstraint("risk_level IN ('Low', 'Medium', 'High')", name="ck_safety_score_level"),
    )


class AIPrediction(db.Model):
    """Audit and analytics store for every AI module prediction."""

    __tablename__ = "ai_predictions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    prediction_type = db.Column(db.String(32), nullable=False, index=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    input_summary_json = db.Column(db.Text, nullable=False, default="{}")
    output_json = db.Column(db.Text, nullable=False, default="{}")
    predicted_label = db.Column(db.String(64), nullable=False, default="")
    confidence = db.Column(db.Float, nullable=False, default=0.0)
    explanation = db.Column(db.Text, nullable=False, default="")
    data_origin = db.Column(db.String(32), nullable=False, default="demo_synthetic", index=True)
    model_version = db.Column(db.String(48), nullable=False, default="v2.0")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class GeofenceEvent(db.Model):
    """Triggered when a consented tourist enters/exits a safe, risk, or restricted zone."""

    __tablename__ = "geofence_events"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    zone_type = db.Column(db.String(16), nullable=False, index=True)
    zone_id = db.Column(db.Integer, nullable=False)
    zone_name = db.Column(db.String(120), nullable=False)
    event_type = db.Column(db.String(24), nullable=False, default="entered")
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    distance_m = db.Column(db.Float, nullable=False, default=0.0)
    acknowledged = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    __table_args__ = (
        db.CheckConstraint("zone_type IN ('safe', 'risk', 'restricted')", name="ck_geofence_zone_type"),
        db.CheckConstraint("event_type IN ('entered', 'exited', 'restricted_alert')", name="ck_geofence_event_type"),
    )


class EmergencyEvidence(db.Model):
    """Securely stored photo/audio/document evidence attached to an SOS alert."""

    __tablename__ = "emergency_evidence"

    id = db.Column(db.Integer, primary_key=True)
    sos_alert_id = db.Column(db.Integer, db.ForeignKey("sos_alerts.id", ondelete="CASCADE"), nullable=False, index=True)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    evidence_type = db.Column(db.String(24), nullable=False, default="photo")
    file_path = db.Column(db.String(255), nullable=False)
    original_filename = db.Column(db.String(160), nullable=False, default="")
    mime_type = db.Column(db.String(80), nullable=False, default="")
    file_size = db.Column(db.Integer, nullable=False, default=0)
    ai_accident_analysis_json = db.Column(db.Text, nullable=False, default="{}")
    notes = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class RescueAssignment(TimestampMixin, db.Model):
    """Detailed rescue team dispatch & acceptance lifecycle per SOS alert."""

    __tablename__ = "rescue_assignments"

    id = db.Column(db.Integer, primary_key=True)
    sos_alert_id = db.Column(db.Integer, db.ForeignKey("sos_alerts.id", ondelete="CASCADE"), nullable=False, index=True)
    rescue_team_id = db.Column(db.Integer, db.ForeignKey("rescue_teams.id", ondelete="CASCADE"), nullable=False, index=True)
    assigned_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status = db.Column(db.String(24), nullable=False, default="Offered", index=True)
    rejection_reason = db.Column(db.Text, nullable=False, default="")
    eta_minutes = db.Column(db.Integer, nullable=True)
    distance_km = db.Column(db.Float, nullable=True)
    team_latitude = db.Column(db.Float, nullable=True)
    team_longitude = db.Column(db.Float, nullable=True)
    accepted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    arrived_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    notes = db.Column(db.Text, nullable=False, default="")

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('Offered', 'Accepted', 'Rejected', 'En Route', 'On Scene', 'Completed')",
            name="ck_assignment_status",
        ),
    )
