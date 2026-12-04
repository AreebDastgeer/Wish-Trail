"""Paths blueprint: path discovery, decisions and inline questions."""

from flask import (
    Blueprint,
    abort,
    redirect,
    render_template,
    request,
    session,
)

from app.ai_schemas import AIResponseInvalidError
from app.extensions import db, limiter
from app.models.journey import JourneyStatus
from app.models.path import Path, PathStatus
from app.models.session import UserSession
from app.services.ai_quota import QuotaExhaustedError
from app.services.ai_service import AIService, AIUnavailableError
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    PathCapReachedError,
    _as_uuid,
    _parse_wish_summary,
)
from app.services.state_machine import StateTransitionError
from app.validators import InputValidator, ValidationError

paths_bp = Blueprint("paths", __name__)

HOLDING_MESSAGE = "The spirits are quiet right now. Your words are safe. Try again in a moment."
CAP_MESSAGE = (
    "Enough paths have been laid out. Choose one of them, or revisit your wish "
    "to look for different ones."
)
SIMILAR_NOTICE = "Those paths were too alike to be useful. Try again for a different spread."


def _current_session_id():
    sid = _as_uuid(session.get("session_id"))
    if sid is None or db.session.get(UserSession, sid) is None:
        return None
    return sid


def _redirect_for(journey):
    if journey is None or journey.status == JourneyStatus.WISH_DISCOVERY:
        return redirect("/wish", code=302)
    if journey.status == JourneyStatus.COMMITMENT:
        return redirect("/commitment", code=302)
    return redirect("/journey", code=302)


def _visible_paths(journey_id):
    return (
        db.session.execute(
            db.select(Path)
            .where(Path.journey_id == journey_id, Path.status != PathStatus.REJECTED)
            .order_by(Path.created_at, Path.generation_batch, Path.title)
        )
        .scalars()
        .all()
    )


def _list(journey, status=200, **kwargs):
    """Render the full path list partial."""
    return (
        render_template(
            "partials/_path_list.html", paths=_visible_paths(journey.id), **kwargs
        ),
        status,
    )


def _guard():
    """Return (session_id, journey, redirect_response). Response non-None means stop."""
    session_id = _current_session_id()
    if session_id is None:
        return None, None, redirect("/", code=302)
    journey = JourneyService.get_active_journey(session_id)
    if journey is None or journey.status != JourneyStatus.PATH_DISCOVERY:
        return session_id, journey, _redirect_for(journey)
    return session_id, journey, None


def _handle_service_error(exc, journey, new_paths=None):
    """Map a service error to a response. Re-raises nothing; aborts 404 where needed."""
    shown = new_paths or []
    if isinstance(exc, ValidationError):
        return (
            render_template(
                "partials/_path_list.html",
                paths=_visible_paths(journey.id),
                error=exc.message,
            ),
            400,
        )
    if isinstance(exc, QuotaExhaustedError):
        return _list(journey, holding=exc.message)
    if isinstance(exc, AIUnavailableError):
        return _list(journey, holding=HOLDING_MESSAGE)
    if isinstance(exc, PathCapReachedError):
        return _list(journey, cap_reached=True, cap_message=CAP_MESSAGE)
    if isinstance(exc, StateTransitionError):
        return redirect("/journey", code=302)
    if isinstance(exc, JourneyNotFoundError):
        abort(404)
    raise exc


_SERVICE_ERRORS = (
    ValidationError,
    QuotaExhaustedError,
    AIUnavailableError,
    PathCapReachedError,
    StateTransitionError,
    JourneyNotFoundError,
)


@paths_bp.get("")
@paths_bp.get("/")
def paths_page():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    journey = JourneyService.get_active_journey(session_id)
    if journey is None or journey.status != JourneyStatus.PATH_DISCOVERY:
        return _redirect_for(journey)
    return render_template("path_discovery.html", paths=_visible_paths(journey.id))


@paths_bp.post("/generate")
@limiter.limit("5 per minute")
def paths_generate():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        new_paths = JourneyService.generate_paths(journey.id, session_id)
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    if not new_paths:
        return _list(journey, notice=SIMILAR_NOTICE)
    return render_template("partials/_path_list.html", paths=new_paths)


@paths_bp.post("/accept")
def paths_accept():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        JourneyService.accept_path(journey.id, session_id, request.form.get("path_id"))
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return redirect("/commitment", code=302)


@paths_bp.post("/reject")
def paths_reject():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        JourneyService.reject_path(
            journey.id,
            session_id,
            request.form.get("path_id"),
            request.form.get("reason", ""),
        )
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return _list(journey)


@paths_bp.post("/variant")
@limiter.limit("5 per minute")
def paths_variant():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        path = JourneyService.request_path_variant(
            journey.id,
            session_id,
            request.form.get("path_id"),
            request.form.get("modification_request", ""),
        )
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return render_template("partials/_path_list.html", paths=[path])


@paths_bp.post("/propose")
def paths_propose():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        path = JourneyService.propose_own_path(
            journey.id, session_id, request.form.get("free_text", "")
        )
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return render_template("partials/_path_list.html", paths=[path])


def _validate_path_question(data):
    if not isinstance(data, dict) or not isinstance(data.get("answer"), str):
        raise AIResponseInvalidError("answer must be a string")
    if not data["answer"].strip():
        raise AIResponseInvalidError("answer must not be empty")


@paths_bp.post("/question")
@limiter.limit("10 per minute")
def paths_question():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        owned = JourneyService._get_owned(journey.id, session_id)
        path = JourneyService._get_owned_path(owned, request.form.get("path_id"))
        question = InputValidator.validate_wish_text(request.form.get("question", ""))
        context = {
            "wish_summary": _parse_wish_summary(owned.current_wish or ""),
            "path": {"title": path.title, "description": path.description},
            "question": question,
        }
        response = AIService.call(
            "path_question", context, _validate_path_question, session_id
        )
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return render_template(
        "partials/_path_answer.html", path=path, question=question, answer=response["answer"]
    )
