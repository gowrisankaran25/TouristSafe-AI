"""TouristSafe AI application factory."""
from __future__ import annotations

import os
from datetime import datetime

from flask import Flask, jsonify, render_template, request, url_for
from flask_login import current_user

from config import config

from .extensions import csrf, db, login_manager, mail, migrate, socketio


def create_app(config_name: str | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(config[config_name or os.environ.get("FLASK_CONFIG", "default")])

    # Ensure instance / model / upload directories exist before extensions start.
    config_obj = config[config_name or os.environ.get("FLASK_CONFIG", "default")]
    config_obj.init_app(app)

    db.init_app(app)
    login_manager.init_app(app)
    mail.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    socketio.init_app(app)

    from .models import User  # noqa: E402
    from .security import apply_security_headers  # noqa: E402

    @login_manager.user_loader
    def load_user(user_id):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @login_manager.request_loader
    def load_user_from_request(req):
        auth_header = req.headers.get("Authorization", "").strip()
        token = ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
        elif req.headers.get("X-API-Token"):
            token = req.headers.get("X-API-Token", "").strip()
        if token:
            user = User.find_by_api_token(token)
            if user:
                req._stateless_token_auth = True
            return user
        return None

    @app.teardown_request
    def _clear_stateless_login_user(_exc=None):
        if getattr(request, "_stateless_token_auth", False):
            from flask import g

            g.pop("_login_user", None)

    @app.after_request
    def _security_headers(response):
        return apply_security_headers(response)

    @login_manager.unauthorized_handler
    def unauthorized():
        if request.is_json or request.path.startswith("/api/"):
            return jsonify({"error": "Authentication required"}), 401
        return render_template("errors/403.html", reason="Please log in to continue.", code=401), 401

    # Blueprints
    from .auth import auth_bp
    from .tourist import tourist_bp
    from .emergency import emergency_bp
    from .admin import admin_bp
    from .rescue import rescue_bp
    from .chatbot import chatbot_bp
    from .ai_engine import ai_bp

    for blueprint in (auth_bp, tourist_bp, emergency_bp, admin_bp, rescue_bp, chatbot_bp, ai_bp):
        app.register_blueprint(blueprint)

    @app.route("/health")
    def health():
        resp = jsonify({"status": "ok", "service": "TouristSafe AI", "time": datetime.utcnow().isoformat()})
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp

    @app.route("/offline")
    def offline():
        """Static-friendly fallback page cached by the service worker."""
        return render_template("offline.html")

    @app.route("/sw.js")
    def service_worker():
        """Serve the service worker from the site root with full-page scope."""
        response = app.send_static_file("sw.js")
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.mimetype = "application/javascript"
        return response

    @app.context_processor
    def inject_globals():
        unread_notifications = 0
        if current_user.is_authenticated:
            try:
                from .notifications.service import unread_count

                unread_notifications = unread_count(current_user.id)
            except Exception:
                unread_notifications = 0

        def page_url(page):
            """Build a URL for the current view with the page argument replaced."""
            if not request.endpoint:
                return "#"
            args = request.args.to_dict(flat=True)
            args["page"] = page
            merged = dict(request.view_args or {})
            merged.update(args)
            return url_for(request.endpoint, **merged)

        return {
            "current_year": datetime.utcnow().year,
            "emergency_number": "112",
            "current_role": current_user.role if current_user.is_authenticated else None,
            "unread_notifications": unread_notifications,
            "page_url": page_url,
        }

    @app.template_filter("datetime_short")
    def datetime_short(value):
        if not value:
            return "—"
        return value.strftime("%d %b %Y, %H:%M") + " UTC"

    @app.template_filter("timeago")
    def timeago(value):
        if not value:
            return "—"
        delta = datetime.utcnow() - value.replace(tzinfo=None)
        seconds = int(delta.total_seconds())
        if seconds < 60:
            return "just now"
        if seconds < 3600:
            return f"{seconds // 60} min ago"
        if seconds < 86400:
            return f"{seconds // 3600} h ago"
        return f"{seconds // 86400} d ago"

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("errors/403.html", reason="You do not have permission to view this page.", code=403), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html", reason="The page you requested does not exist.", code=404), 404

    @app.errorhandler(500)
    def internal_error(error):
        db.session.rollback()
        return render_template("errors/500.html", reason="Something went wrong. Please try again.", code=500), 500

    @app.cli.command("init-db")
    def init_db_command():
        """Create all database tables."""
        db.create_all()
        print("Database tables created.")

    from .cli import register_commands  # noqa: E402

    register_commands(app)

    # Run additive schema upgrades once at process startup instead of on the
    # first HTTP request. Health checks and socket clients never trigger DDL.
    if not app.config.get("TESTING"):
        from scripts.migrate_db import upgrade_schema

        with app.app_context():
            upgrade_schema()

    from .background import start_background_worker  # noqa: E402

    start_background_worker(app)

    return app
