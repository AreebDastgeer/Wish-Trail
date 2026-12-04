"""Journey blueprint: contextual re-entry, progress, blockers, wish revision, closure."""

from flask import Blueprint, abort, redirect, render_template, request, session

from app.extensions import db, limiter
from app.models.journey import JourneyStatus
from app.models.milestone import ProgressLog
from app.models.session import UserSession
from app.services.ai_quota import QuotaExhaustedError
from app.services.ai_service import AIUnavailableError
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    ProposalAlreadyAppliedError,
    _as_uuid,
)
from app.services.state_machine import StateTransitionError
from app.validators import ValidationError

journey_bp = Blueprint("journey", __name__)

HOLDING_MESSAGE = "The spirits are quiet right now. Your words are safe. Try again in a moment."
DIVERGENCE_WARNING = (
    "Your wish has drifted far from where you began. Your plan may no longer "
    "fit it; consider revisiting your path."
)

_STAGE_URLS = {
    JourneyStatus.WISH_DISCOVERY: "/wish",
    JourneyStatus.PATH_DISCOVERY: "/paths",
    JourneyStatus.COMMITMENT: "/commitment",
}


def _current_session_id():
    sid = _as_uuid(session.get("session_id"))
    if sid is None or db.session.get(UserSession, sid) is None:
        return None
    return sid


def _guard():
    """Return (session_id, journey, redirect_response). Response non-None means stop."""
    session_id = _current_session_id()
    if session_id is None:
        return None, None, redirect("/", code=302)
    journey = JourneyService.get_active_journey(session_id)
    if journey is None:
        return session_id, None, redirect("/journey/history", code=302)
    stage_url = _STAGE_URLS.get(journey.status)
    if stage_url is not None:
        return session_id, journey, redirect(stage_url, code=302)
    return session_id, journey, None


def _render_journey(session_id, journey, status=200, **extra):
    detail = JourneyService.get_journey_detail(journey.id, session_id)
    reentry = JourneyService.get_contextual_reentry(session_id)
    open_blockers = [
        {**b, "milestone_title": m["title"]}
        for m in detail["milestones"]
        for b in m["blockers"]
        if not b["resolved"]
    ]
    return (
        render_template(
            "journey.html",
            journey=detail,
            reentry=reentry,
            open_blockers=open_blockers,
            diverged=bool(detail["wish_plan_divergence"]),
            divergence_warning=DIVERGENCE_WARNING,
            **extra,
        ),
        status,
    )


def _handle_error(exc, session_id, journey):
    if isinstance(exc, ValidationError):
        return _render_journey(session_id, journey, status=400, error=exc.message)
    if isinstance(exc, QuotaExhaustedError):
        return _render_journey(session_id, journey, holding=exc.message)
    if isinstance(exc, AIUnavailableError):
        return _render_journey(session_id, journey, holding=HOLDING_MESSAGE)
    if isinstance(exc, ProposalAlreadyAppliedError):
        return _render_journey(session_id, journey, status=409, error=str(exc))
    if isinstance(exc, StateTransitionError):
        return redirect("/journey/history", code=302)
    if isinstance(exc, JourneyNotFoundError):
        abort(404)
    raise exc


_SERVICE_ERRORS = (
    ValidationError,
    QuotaExhaustedError,
    AIUnavailableError,
    ProposalAlreadyAppliedError,
    StateTransitionError,
    JourneyNotFoundError,
)


@journey_bp.get("")
@journey_bp.get("/")
def journey_page():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    reentry = JourneyService.get_contextual_reentry(session_id)
    if reentry.get("active_journey") is None:
        return redirect("/journey/history", code=302)
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    html, _ = _render_journey(session_id, journey)
    return html


@journey_bp.get("/history")
def journey_history():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    history = JourneyService.get_journey_history(session_id)
    active = JourneyService.get_active_journey(session_id)
    return render_template("returning.html", history=history, has_active=active is not None)


@journey_bp.get("/detail")
def journey_detail():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    journey = JourneyService.get_active_journey(session_id)
    if journey is None:
        return redirect("/journey/history", code=302)
    detail = JourneyService.get_journey_detail(journey.id, session_id)
    log = (
        db.session.execute(
            db.select(ProgressLog)
            .where(ProgressLog.journey_id == journey.id)
            .order_by(ProgressLog.created_at.asc())
        )
        .scalars()
        .all()
    )
    entries = [
        {
            "entry_type": e.entry_type,
            "created_at": e.created_at,
        }
        for e in log
    ]
    return render_template("journey_detail.html", journey=detail, log=entries)


@journey_bp.post("/milestone/update")
def milestone_update():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        JourneyService.update_milestone_status(
            journey.id,
            session_id,
            request.form.get("milestone_id"),
            "completed",
            request.form.get("note", ""),
        )
    except _SERVICE_ERRORS as exc:
        return _handle_error(exc, session_id, journey)
    return redirect("/journey", code=302)


@journey_bp.post("/blocker/report")
@limiter.limit("10 per minute")
def blocker_report():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        coaching = JourneyService.report_blocker(
            journey.id,
            session_id,
            request.form.get("milestone_id"),
            request.form.get("description", ""),
        )
    except _SERVICE_ERRORS as exc:
        return _handle_error(exc, session_id, journey)
    # Only proposal UUIDs and display text reach the template.
    html, _ = _render_journey(session_id, journey, coaching=coaching)
    return html


@journey_bp.post("/blocker/confirm")
def blocker_confirm():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        JourneyService.confirm_coaching_change(
            journey.id, session_id, request.form.get("proposal_id")
        )
    except _SERVICE_ERRORS as exc:
        return _handle_error(exc, session_id, journey)
    db.session.expire_all()
    return _render_journey(session_id, journey, notice="That change has been applied.")


@journey_bp.post("/blocker/resolve")
def blocker_resolve():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        JourneyService.resolve_blocker(
            journey.id, session_id, request.form.get("blocker_id")
        )
    except _SERVICE_ERRORS as exc:
        return _handle_error(exc, session_id, journey)
    return redirect("/journey", code=302)


@journey_bp.post("/wish/revise")
def wish_revise():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        JourneyService.revise_wish(
            journey.id, session_id, request.form.get("new_wish_text", "")
        )
    except _SERVICE_ERRORS as exc:
        return _handle_error(exc, session_id, journey)
    db.session.expire_all()
    return _render_journey(session_id, journey, notice="Your wish has been revised.")


def _close(action):
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    try:
        # The service writes the JOURNEY_COMPLETED / JOURNEY_ARCHIVED log entry.
        action(journey.id, session_id)
    except _SERVICE_ERRORS as exc:
        return _handle_error(exc, session_id, journey)
    return redirect("/journey/history", code=302)


@journey_bp.post("/complete")
def complete():
    return _close(JourneyService.complete_journey)


@journey_bp.post("/archive")
def archive():
    return _close(JourneyService.archive_journey)
