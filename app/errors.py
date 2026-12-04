"""Error handlers. Each handler is registered in register_error_handlers()."""

import math
import time

from flask import flash, redirect, render_template, request
from werkzeug.exceptions import TooManyRequests

from app.services.state_machine import StateTransitionError
from app.validators import ValidationError

from app.extensions import limiter

_DEFAULT_RETRY_SECONDS = 60


def _retry_after_seconds(error):
    """Seconds until the exceeded limit window resets (best effort, at least 1)."""
    seconds = None
    try:
        current = limiter.current_limit
        if current is not None and current.reset_at:
            seconds = math.ceil(current.reset_at - time.time())
    except Exception:  # pragma: no cover - defensive
        seconds = None
    if seconds is None:
        try:
            seconds = int(error.limit.limit.get_expiry())
        except Exception:
            seconds = _DEFAULT_RETRY_SECONDS
    return max(1, min(seconds, 3600))


def _humanize(seconds):
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = -(-seconds // 60)
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def handle_429(error):
    seconds = _retry_after_seconds(error)
    fragment = request.headers.get("X-Requested-With") == "fetch"
    template = "errors/429_fragment.html" if fragment else "errors/429.html"
    body = render_template(template, retry_seconds=seconds, retry_text=_humanize(seconds))
    return body, 429, {"Retry-After": str(seconds), "Content-Type": "text/html; charset=utf-8"}


def _is_fetch():
    return request.headers.get("X-Requested-With") == "fetch"


def _render_error(status, **context):
    """Render errors/<status>.html (or its fragment for fetch requests).

    Bodies are static text or a validator message written by this app. Exception
    text, tracebacks, paths, session IDs and tokens are never passed in.
    """
    template = f"errors/{status}_fragment.html" if _is_fetch() else f"errors/{status}.html"
    return render_template(template, **context), status, {"Content-Type": "text/html; charset=utf-8"}


def handle_404(error):
    return _render_error(404)


def handle_403(error):
    return _render_error(403)


def handle_500(error):
    """Generic error page. Flask has already logged the original exception.

    Fetch requests get a fragment; app.js shows its own generic message for 5xx,
    so the fragment is only a fallback. Falls back to plain text if rendering
    itself fails, so the handler can never raise or leak details.
    """
    try:
        return _render_error(500)
    except Exception:
        return (
            "Something went wrong. Please try again in a moment.",
            500,
            {"Content-Type": "text/plain; charset=utf-8"},
        )


def handle_state_transition(error):
    """409: the requested move is not allowed from the current state."""
    flash("That step is not available right now. Here is where your journey stands.", "info")
    return redirect("/journey", code=302)


def handle_validation(error):
    """422: fallback for a ValidationError no blueprint handled locally.

    Blueprints re-render their own forms with field errors; this only catches
    stragglers. error.message is authored by InputValidator and HTML-escaped.
    """
    return _render_error(422, message=error.message)


def register_error_handlers(flask_app):
    flask_app.register_error_handler(429, handle_429)
    flask_app.register_error_handler(TooManyRequests, handle_429)
    flask_app.register_error_handler(404, handle_404)
    flask_app.register_error_handler(403, handle_403)
    flask_app.register_error_handler(500, handle_500)
    flask_app.register_error_handler(StateTransitionError, handle_state_transition)
    flask_app.register_error_handler(ValidationError, handle_validation)

