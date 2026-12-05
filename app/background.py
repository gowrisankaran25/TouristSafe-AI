"""In-process background maintenance worker.

The worker performs two safety-critical jobs without requiring an administrator
to keep a dashboard open:

* SLA escalation of unacknowledged ``Pending`` SOS alerts.
* Retries of failed email / SMS / push notification deliveries.

It is deliberately dependency-free (a daemon thread) so the development setup
and small single-process deployments keep working out of the box. Production
deployments that run multiple application processes should set
``BACKGROUND_JOBS_ENABLED=false`` and run these jobs from a dedicated
scheduler/Celery/RQ worker instead.
"""
from __future__ import annotations

import os
import threading
import time

_WORKER_LOCK = threading.Lock()
_WORKER_STARTED = False
_STOP_EVENT = threading.Event()
_LAST_RETRY_AT = 0.0


def run_maintenance_cycle(app) -> dict:
    """Run one escalation + notification-retry pass inside an app context."""
    global _LAST_RETRY_AT

    from .emergency.routes import evaluate_escalations
    from .extensions import db
    from .notifications.service import retry_failed_notifications

    summary = {"escalated": 0, "retry": None}

    with app.app_context():
        try:
            escalated = evaluate_escalations()
            summary["escalated"] = len(escalated)
            if escalated:
                app.logger.info("Background worker escalated %d alert(s)", len(escalated))
        except Exception:  # pragma: no cover - defensive logging around a thread
            app.logger.exception("Background escalation check failed")
            db.session.rollback()

        retry_interval = max(60, int(app.config.get("NOTIFICATION_RETRY_INTERVAL_SECONDS", 900)))
        if time.monotonic() - _LAST_RETRY_AT >= retry_interval:
            _LAST_RETRY_AT = time.monotonic()
            try:
                result = retry_failed_notifications()
                summary["retry"] = result
                if result.get("attempted"):
                    app.logger.info("Background notification retry: %s", result)
            except Exception:  # pragma: no cover - defensive logging around a thread
                app.logger.exception("Background notification retry failed")
                db.session.rollback()

        db.session.remove()

    return summary


def _worker_loop(app, interval_seconds: int) -> None:
    app.logger.info("Background safety worker started (interval=%ss)", interval_seconds)
    while not _STOP_EVENT.wait(interval_seconds):
        try:
            run_maintenance_cycle(app)
        except Exception:  # pragma: no cover - keep the daemon alive
            app.logger.exception("Background maintenance cycle crashed")
    app.logger.info("Background safety worker stopped")


def start_background_worker(app):
    """Start the daemon worker exactly once, unless disabled/testing."""
    global _WORKER_STARTED

    if app.config.get("TESTING") or not app.config.get("BACKGROUND_JOBS_ENABLED", True):
        return None

    # The Werkzeug debug reloader imports the application twice. Only start the
    # worker in the reloaded child process to avoid duplicate jobs.
    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return None

    with _WORKER_LOCK:
        if _WORKER_STARTED:
            return None
        _WORKER_STARTED = True
        _STOP_EVENT.clear()

    interval = max(10, int(app.config.get("BACKGROUND_JOB_INTERVAL_SECONDS", 60)))
    thread = threading.Thread(
        target=_worker_loop,
        args=(app, interval),
        name="touristsafe-maintenance",
        daemon=True,
    )
    thread.start()
    app.extensions.setdefault("touristsafe_worker", {})["thread"] = thread
    return thread


def stop_background_worker() -> None:
    """Signal the worker to stop (used by tests and graceful shutdown)."""
    _STOP_EVENT.set()
