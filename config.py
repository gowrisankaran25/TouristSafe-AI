"""Application configuration for TouristSafe AI.

All secrets and deployment-specific values are read from environment variables.
See ``.env.example`` for the full list of supported variables.
"""
from __future__ import annotations

import os
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _database_uri() -> str:
    """Return the configured SQLAlchemy URI with a safe local SQLite default."""
    uri = os.environ.get("DATABASE_URL", "").strip()
    if uri.startswith("postgres://"):      # Heroku-style URL
        uri = "postgresql://" + uri[len("postgres://"):]
    if uri.startswith("postgresql://"):
        # SQLAlchemy 2.x resolves the bare postgresql:// dialect to psycopg2.
        # Production installs psycopg 3, so select that driver explicitly when
        # it is available. URLs that already declare a driver are untouched.
        try:
            import psycopg  # noqa: F401
        except ImportError:
            pass
        else:
            uri = "postgresql+psycopg://" + uri[len("postgresql://"):]
    if uri:
        return uri
    return "sqlite:///" + os.path.join(BASE_DIR, "instance", "touristsafe.db")


class Config:
    """Base configuration shared by every environment."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-secret-change-in-production")
    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    # Flask-Login
    LOGIN_VIEW = "auth.login"
    LOGIN_MESSAGE = "Please log in to access that page."
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # CSRF (Flask-WTF)
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # Uploads / requests
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024
    EVIDENCE_UPLOAD_FOLDER = os.path.join(BASE_DIR, "app", "static", "uploads", "evidence")
    DATASET_UPLOAD_FOLDER = os.path.join(BASE_DIR, "instance", "datasets")
    ALLOWED_EVIDENCE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif", "mp3", "wav", "ogg", "webm", "pdf", "txt"}
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

    # Security & Rate Limiting
    RATE_LIMIT_ENABLED = os.environ.get("RATE_LIMIT_ENABLED", "true").lower() in ("1", "true", "yes")
    RATE_LIMIT_DEFAULT_PER_MINUTE = int(os.environ.get("RATE_LIMIT_DEFAULT_PER_MINUTE", "120"))
    RATE_LIMIT_AUTH_PER_MINUTE = int(os.environ.get("RATE_LIMIT_AUTH_PER_MINUTE", "20"))
    SOS_ESCALATION_MINUTES = int(os.environ.get("SOS_ESCALATION_MINUTES", "5"))

    # Background maintenance worker (SLA escalation + notification retries).
    # Disable for multi-process deployments where a dedicated scheduler/queue
    # worker should own these jobs instead.
    BACKGROUND_JOBS_ENABLED = os.environ.get("BACKGROUND_JOBS_ENABLED", "true").lower() in (
        "1", "true", "yes", "on"
    )
    BACKGROUND_JOB_INTERVAL_SECONDS = int(os.environ.get("BACKGROUND_JOB_INTERVAL_SECONDS", "60"))
    NOTIFICATION_RETRY_INTERVAL_SECONDS = int(
        os.environ.get("NOTIFICATION_RETRY_INTERVAL_SECONDS", "900")
    )

    # Flask-Mail — disabled unless MAIL_USERNAME / MAIL_PASSWORD are supplied.
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() in ("1", "true", "yes")
    MAIL_USE_SSL = os.environ.get("MAIL_USE_SSL", "false").lower() in ("1", "true", "yes")
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER") or MAIL_USERNAME or "noreply@touristsafe.local"
    ALERT_EMAIL_RECIPIENTS = [
        addr.strip() for addr in os.environ.get("ALERT_EMAIL_RECIPIENTS", "").split(",") if addr.strip()
    ]

    # SMS gateway — a generic HTTP POST JSON gateway. Never enabled without credentials.
    SMS_GATEWAY_URL = os.environ.get("SMS_GATEWAY_URL", "")
    SMS_GATEWAY_API_KEY = os.environ.get("SMS_GATEWAY_API_KEY", "")
    SMS_SENDER_ID = os.environ.get("SMS_SENDER_ID", "TSAFE")

    # Optional Firebase Cloud Messaging (Legacy server key or HTTP v1 endpoint)
    FCM_SERVER_KEY = os.environ.get("FCM_SERVER_KEY", "")
    FCM_VAPID_PUBLIC_KEY = os.environ.get("FCM_VAPID_PUBLIC_KEY", "")

    # Optional Open-Meteo live weather lookup (no API key required; graceful fallback when offline)
    LIVE_WEATHER_ENABLED = os.environ.get("LIVE_WEATHER_ENABLED", "false").lower() in ("1", "true", "yes")

    # Application behaviour
    LOCATION_SHARING_CONSENT_REQUIRED = True
    SOS_CONFIRMATION_REQUIRED = True
    AI_MODEL_PATH = os.path.join(BASE_DIR, "app", "ai_engine", "models", "risk_model.joblib")
    AI_SUITE_MODEL_PATH = os.path.join(BASE_DIR, "app", "ai_engine", "models", "ai_suite.joblib")
    DEMO_MODE = os.environ.get("DEMO_MODE", "true").lower() in ("1", "true", "yes")

    @staticmethod
    def init_app(app):
        for folder in (
            os.path.join(BASE_DIR, "instance"),
            os.path.join(BASE_DIR, "instance", "datasets"),
            os.path.join(BASE_DIR, "app", "ai_engine", "models"),
            os.path.join(BASE_DIR, "app", "static", "uploads"),
            os.path.join(BASE_DIR, "app", "static", "uploads", "evidence"),
        ):
            os.makedirs(folder, exist_ok=True)


class DevelopmentConfig(Config):
    DEBUG = True
    TESTING = False


class TestingConfig(Config):
    DEBUG = False
    TESTING = True
    WTF_CSRF_ENABLED = False
    RATE_LIMIT_ENABLED = False
    BACKGROUND_JOBS_ENABLED = False
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", "sqlite:///:memory:")
    MAIL_SUPPRESS_SEND = True
    SERVER_NAME = "localhost"


class ProductionConfig(Config):
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"
    # Production must never inherit the permissive development default. An
    # explicit DEMO_MODE=true is still rejected by init_app below.
    DEMO_MODE = os.environ.get("DEMO_MODE", "false").lower() in ("1", "true", "yes")

    @staticmethod
    def init_app(app):
        Config.init_app(app)
        secret = str(app.config.get("SECRET_KEY") or "")
        if secret in {"", "dev-only-secret-change-in-production", "replace-with-a-long-random-string-in-production"}:
            raise RuntimeError(
                "SECRET_KEY must be set to a long random value in production (see render.yaml)."
            )
        if app.config.get("DEMO_MODE"):
            raise RuntimeError("DEMO_MODE must be false in production.")


config = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
    "default": DevelopmentConfig,
}
