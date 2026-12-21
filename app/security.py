"""Security middleware: rate limiting, API token/session auth, secure uploads, HTTP headers."""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import defaultdict, deque
from functools import wraps

from flask import current_app, jsonify, request
from flask_login import current_user
from werkzeug.utils import secure_filename

from .models import User

# Sliding-window in-memory rate-limit buckets keyed by (scope, client_key)
_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_BUCKET_LOCK = threading.Lock()


def reset_rate_limits() -> None:
    """Clear all rate-limit counters (useful in automated tests)."""
    with _BUCKET_LOCK:
        _BUCKETS.clear()


def check_rate_limit(scope: str, limit: int, window_seconds: int = 60, identity: str | None = None) -> tuple[bool, int]:
    """Return (allowed, retry_after_seconds) for a sliding-window bucket."""
    if not current_app.config.get("RATE_LIMIT_ENABLED", True):
        return True, 0
    key_id = identity or (
        f"user:{current_user.id}" if current_user.is_authenticated else f"ip:{request.remote_addr or 'local'}"
    )
    bucket_key = f"{scope}:{key_id}"
    now = time.monotonic()
    cutoff = now - window_seconds
    with _BUCKET_LOCK:
        dq = _BUCKETS[bucket_key]
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= limit:
            retry_after = max(1, int(dq[0] + window_seconds - now) + 1)
            return False, retry_after
        dq.append(now)
    return True, 0


def rate_limit(limit: int | None = None, window_seconds: int = 60, scope: str = "api"):
    """Decorator enforcing per-minute sliding-window rate limits."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            max_req = limit if limit is not None else current_app.config.get("RATE_LIMIT_DEFAULT_PER_MINUTE", 120)
            allowed, retry_after = check_rate_limit(scope, max_req, window_seconds)
            if not allowed:
                if request.is_json or request.path.startswith("/api/"):
                    resp = jsonify({"error": "Rate limit exceeded. Please slow down.", "retry_after": retry_after})
                    resp.status_code = 429
                    resp.headers["Retry-After"] = str(retry_after)
                    return resp
                return (
                    f"Too many requests. Please wait {retry_after} seconds and try again.",
                    429,
                    {"Retry-After": str(retry_after)},
                )
            return view(*args, **kwargs)

        return wrapped

    return decorator


def resolve_api_user() -> User | None:
    """Authenticate an API caller via Flask-Login session OR Bearer / X-API-Token header.

    Uses Flask-Login's request_loader cleanly so stateless Bearer requests do NOT
    mint a persistent session cookie.
    """
    if current_user.is_authenticated:
        return current_user
    auth_header = request.headers.get("Authorization", "").strip()
    token = ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    elif request.headers.get("X-API-Token"):
        token = request.headers.get("X-API-Token", "").strip()
    if token:
        return User.find_by_api_token(token)
    return None


def api_auth_required(*roles):
    """Require either an authenticated session OR a valid API token, optionally restricted by role."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = resolve_api_user()
            if not user or not user.is_authenticated:
                return jsonify({"error": "Authentication required (session cookie or Bearer token)"}), 401
            if roles and user.role not in roles:
                return jsonify({"error": "Insufficient permissions"}), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator


def save_secure_upload(
    file_storage,
    subfolder: str = "evidence",
    allowed_extensions: set[str] | None = None,
    folder: str | None = None,
) -> dict:
    """Validate and store an uploaded file safely with a randomized UUID name.

    ``folder`` can override the storage root (used for non-public dataset uploads).
    Returns dict with keys: filename, rel_path, abs_path, mime_type, size, is_image.
    Raises ValueError on validation failure.
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("No file provided.")
    orig_name = secure_filename(file_storage.filename) or "upload"
    if "." not in orig_name:
        raise ValueError("Uploaded file must include an extension.")
    ext = orig_name.rsplit(".", 1)[1].lower()
    allowed = allowed_extensions or set(current_app.config.get("ALLOWED_EVIDENCE_EXTENSIONS", set()))
    if ext not in allowed:
        raise ValueError(f"Unsupported file type '.{ext}'. Allowed: {', '.join(sorted(allowed))}")

    data = file_storage.read()
    max_bytes = int(current_app.config.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024))
    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > max_bytes:
        raise ValueError(f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).")

    is_image = ext in set(current_app.config.get("ALLOWED_IMAGE_EXTENSIONS", {"png", "jpg", "jpeg", "webp"}))
    if is_image:
        from io import BytesIO

        from PIL import Image

        try:
            with Image.open(BytesIO(data)) as img:
                img.verify()
        except Exception as exc:
            raise ValueError("Invalid or corrupted image file.") from exc

    upload_root = folder or current_app.config.get("EVIDENCE_UPLOAD_FOLDER") or os.path.join(
        current_app.root_path, "static", "uploads", subfolder
    )
    os.makedirs(upload_root, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.{ext}"
    abs_path = os.path.join(upload_root, stored_name)
    with open(abs_path, "wb") as handle:
        handle.write(data)

    rel_path = f"uploads/{subfolder}/{stored_name}".replace("\\", "/")
    return {
        "filename": stored_name,
        "original_filename": orig_name[:160],
        "rel_path": rel_path,
        "abs_path": abs_path,
        "mime_type": (file_storage.mimetype or "application/octet-stream")[:80],
        "size": len(data),
        "is_image": is_image,
    }


def apply_security_headers(response):
    """Attach defensive HTTP security headers to every Flask response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "geolocation=(self), microphone=(self), camera=(self)",
    )
    return response
