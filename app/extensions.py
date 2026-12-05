"""Flask extensions, instantiated here and initialised in the application factory."""
from __future__ import annotations

from flask import request
from flask_login import LoginManager
from flask_mail import Mail
from flask_migrate import Migrate
from flask_socketio import SocketIO
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect


class TokenAwareCSRFProtect(CSRFProtect):
    """Enforce CSRF for cookie sessions while permitting valid Bearer API tokens."""

    def protect(self, *args, **kwargs):
        if request.path.startswith("/api/"):
            auth_header = request.headers.get("Authorization", "").strip()
            token = ""
            if auth_header.lower().startswith("bearer "):
                token = auth_header[7:].strip()
            elif request.headers.get("X-API-Token"):
                token = request.headers.get("X-API-Token", "").strip()
            if token:
                from .models import User

                if User.find_by_api_token(token):
                    return None
        return super().protect(*args, **kwargs)


db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message_category = "warning"
mail = Mail()
migrate = Migrate()
csrf = TokenAwareCSRFProtect()

# Threading works on Windows, Linux and macOS without extra native dependencies.
# A production deployment can switch to gevent/eventlet by installing them and
# changing async_mode through the environment variable.
import os  # noqa: E402

socketio = SocketIO(
    cors_allowed_origins=os.environ.get("SOCKETIO_CORS_ORIGINS", "self"),
    async_mode=os.environ.get("SOCKETIO_ASYNC_MODE", "threading"),
    logger=False,
    engineio_logger=False,
)
