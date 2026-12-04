"""Commitment blueprint: milestone proposal, revision and confirmation."""

import json

from flask import Blueprint, abort, redirect, render_template, request, session

from app.extensions import db, limiter
from app.models.journey import JourneyStatus
from app.models.path import Path
from app.models.session import UserSession
from app.models.staged import StagedMilestones
from app.services.ai_quota import QuotaExhaustedError
from app.services.ai_service import AIUnavailableError
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    MilestoneCycleError,
    _as_uuid,
)
from app.services.state_machine import StateTransitionError
from app.validators import ValidationError

commitment_bp = Blueprint("commitment", __name__)

HOLDING_MESSAGE = "The spirits are quiet right now. Your words are safe. Try again in a moment."
# A staged row's revision_count may not reach this value (Req 4 AC2).
MAX_REVISION_COUNT = 4
REVISION_LIMIT = MAX_REVISION_COUNT - 1
LIMIT_MESSAGE = (
    "The trail has been reshaped as many times as it can be. Walk with this "
    "plan, or choose another path to begin again."
)


def _current_session_id():
    sid = _as_uuid(session.get("session_id"))
    if sid is None or db.session.get(UserSession, sid) is None:
        return None
    return sid


def _redirect_for(journey):
    if journey is None or journey.status == JourneyStatus.WISH_DISCOVERY:
        return redirect("/wish", code=302)
    if journey.status == JourneyStatus.PATH_DISCOVERY:
        return redirect("/paths", code=302)
    return redirect("/journey", code=302)


def _guard():
    """Return (session_id, journey, redirect_response). Response non-None means stop."""
    session_id = _current_session_id()
    if session_id is None:
        return None, None, redirect("/", code=302)
    journey = JourneyService.get_active_journey(session_id)
    if journey is None or journey.status != JourneyStatus.COMMITMENT:
        return session_id, journey, _redirect_for(journey)
    return session_id, journey, None


def _staged_row(journey_id):
    return db.session.execute(
        db.select(StagedMilestones).where(StagedMilestones.journey_id == journey_id)
    ).scalar_one_or_none()


def _active_path(journey):
    return db.session.get(Path, journey.active_path_id) if journey.active_path_id else None


def _review(journey, status=200, **kwargs):
    """Render the milestone review partial for the journey's staged row."""
    row = _staged_row(journey.id)
    milestones = json.loads(row.milestones_json) if row is not None else []
    used = row.revision_count if row is not None else 0
    return (
        render_template(
            "partials/_milestone_review.html",
            milestones=milestones,
            has_staged=row is not None,
            revisions_used=used,
            revision_limit=REVISION_LIMIT,
            **kwargs,
        ),
        status,
    )


def _handle_service_error(exc, journey):
    if isinstance(exc, ValidationError):
        return _review(journey, status=400, error=exc.message)
    if isinstance(exc, MilestoneCycleError):
        return _review(journey, status=400, error=str(exc))
    if isinstance(exc, QuotaExhaustedError):
        return _review(journey, holding=exc.message)
    if isinstance(exc, AIUnavailableError):
        return _review(journey, holding=HOLDING_MESSAGE)
    if isinstance(exc, StateTransitionError):
        return redirect("/journey", code=302)
    if isinstance(exc, JourneyNotFoundError):
        abort(404)
    raise exc


_SERVICE_ERRORS = (
    ValidationError,
    MilestoneCycleError,
    QuotaExhaustedError,
    AIUnavailableError,
    StateTransitionError,
    JourneyNotFoundError,
)


def _propose(journey, session_id, row, feedback=None):
    """Shared generate/revise flow. The revision cap is checked before any AI call."""
    if row is not None and row.revision_count + 1 >= MAX_REVISION_COUNT:
        return _review(journey, limit_reached=True, limit_message=LIMIT_MESSAGE)
    try:
        milestones = JourneyService.generate_milestones(
            journey.id, session_id, revision_feedback=feedback
        )
        JourneyService.stage_milestones(journey.id, session_id, milestones)
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return _review(journey)


@commitment_bp.get("")
@commitment_bp.get("/")
def commitment_page():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    html, _ = _review(journey)
    return render_template(
        "commitment.html", path=_active_path(journey), review_html=html
    )


@commitment_bp.post("/generate-milestones")
@limiter.limit("5 per minute")
def generate_milestones():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    return _propose(journey, session_id, _staged_row(journey.id))


@commitment_bp.post("/revise-milestones")
@limiter.limit("5 per minute")
def revise_milestones():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    row = _staged_row(journey.id)
    if row is None:
        abort(404)
    return _propose(journey, session_id, row, request.form.get("feedback", ""))


@commitment_bp.post("/accept-milestones")
def accept_milestones():
    session_id, journey, stop = _guard()
    if stop is not None:
        return stop
    row = _staged_row(journey.id)
    if row is None:
        abort(404)
    try:
        # confirm_milestones persists the rows and removes the staged row atomically.
        JourneyService.confirm_milestones(
            journey.id, session_id, json.loads(row.milestones_json)
        )
    except (ValidationError, MilestoneCycleError) as exc:
        # This form is a normal (non-fetch) post, so re-render the full page.
        message = exc.message if isinstance(exc, ValidationError) else str(exc)
        html, _ = _review(journey, error=message)
        return (
            render_template(
                "commitment.html", path=_active_path(journey), review_html=html
            ),
            400,
        )
    except _SERVICE_ERRORS as exc:
        return _handle_service_error(exc, journey)
    return render_template("milestones_confirmed.html")
