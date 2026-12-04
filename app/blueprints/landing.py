"""Landing blueprint: static landing page and session recovery routes."""

from flask import (
    Blueprint,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
)

from app.extensions import limiter
from app.services.session_service import SessionService
from app.validators import InputValidator, ValidationError

landing_bp = Blueprint("landing", __name__)


@landing_bp.get("/")
def index():
    # Static page: no database or AI call.
    return render_template("landing.html")


@landing_bp.post("/invitation")
@limiter.limit("10 per minute")
def invitation():
    try:
        alias = InputValidator.validate_alias(request.form.get("alias"))
    except ValidationError as exc:
        return render_template("landing.html", error=exc.message), 400
    session_id, raw_token = SessionService.create_session(alias)
    # Establish the session immediately; no need to use the recovery link.
    session.clear()
    session["session_id"] = session_id
    # The token appears only in this response body (readonly input value).
    recovery_url = f"https://{request.host}/return#{raw_token}"
    response = make_response(
        render_template("invitation_confirm.html", recovery_url=recovery_url)
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@landing_bp.get("/return")
def recovery_page():
    # The token lives in the URL fragment and is read client-side by recovery.js.
    return render_template("recovery.html")


@landing_bp.post("/return/verify")
@limiter.limit("20 per minute")
def verify_session():
    payload = request.get_json(silent=True)
    token = payload.get("token") if isinstance(payload, dict) else None
    user_session = SessionService.resolve_session(token)
    if user_session is None:
        return jsonify(error="session not found"), 404
    session.clear()
    session["session_id"] = user_session.id
    SessionService.touch_session(user_session.id)
    return redirect("/journey", code=302)
