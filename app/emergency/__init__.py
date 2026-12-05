"""Emergency blueprint and Socket.IO event registration."""
from .routes import emergency_bp
from . import socket_events  # noqa: F401  (registers socketio handlers on import)

__all__ = ["emergency_bp"]
