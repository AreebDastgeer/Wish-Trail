"""Wish blueprint: wish discovery dialogue, confirmation and skip."""

import json

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
)

from app.extensions import db, limiter
from app.models.journey import JourneyStatus
from app.models.session import UserSession
from app.services.ai_quota import QuotaExhaustedError
from app.services.ai_service import AIUnavailableError
from app.services.journey_service import (
    DiscoveryBudgetReachedError,
    JourneyNotFoundError,
    JourneyService,
    WishAlreadyConfirmedError,
    _as_uuid,
)
from app.services.state_machine import StateTransitionError
from app.validators import InputValidator, ValidationError

wish_bp = Blueprint("wish", __name__)

HOLDING_MESSAGE = "The spirits are quiet right now. Your words are safe. Try again in a moment."
SKIP_WARNING_THRESHOLD = 50
SKIP_WARNING = (
    "We moved on with an incomplete picture of your wish. "
    "Paths may be less tailored until more is known."
)
SESSION_SCORE_KEY = "wish_sufficiency"


def _current_session_id():
    sid = _as_uuid(session.get("session_id"))
    if sid is None or db.session.get(UserSession, sid) is None:
        return None
    return sid


def _log_of(journey):
    return json.loads(journey.discovery_log) if journey.discovery_log else []


def _redirect_after_discovery(journey):
    if journey.status == JourneyStatus.PATH_DISCOVERY:
        return redirect("/paths", code=302)
    return redirect("/journey", code=302)


def _discovery_journey(session_id, create=False):
    """Return (journey, redirect_response). Exactly one is non-None."""
    journey = JourneyService.get_active_journey(session_id)
    if journey is None:
        if not create:
            abort(404)
        journey = JourneyService.create_journey(session_id)
    if journey.status != JourneyStatus.WISH_DISCOVERY:
        return None, _redirect_after_discovery(journey)
    return journey, None


@wish_bp.get("")
@wish_bp.get("/")
def wish_page():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    journey, redirect_response = _discovery_journey(session_id, create=True)
    if redirect_response is not None:
        return redirect_response
    return render_template(
        "wish_discovery.html",
        log=_log_of(journey),
        turn_count=journey.discovery_turn_count,
        turn_budget=JourneyService.DISCOVERY_TURN_BUDGET,
    )


@wish_bp.post("/turn")
@limiter.limit("10 per minute")
def wish_turn():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    journey, redirect_response = _discovery_journey(session_id)
    if redirect_response is not None:
        return redirect_response

    message = request.form.get("message", "")
    try:
        turn = JourneyService.record_discovery_turn(journey.id, session_id, message)
    except ValidationError as exc:
        return render_template(
            "partials/_dialogue_turn.html", error=exc.message, retained_text=message
        ), 400
    except DiscoveryBudgetReachedError as exc:
        return render_template(
            "partials/_dialogue_turn.html",
            budget_reached=True,
            budget_message=exc.message,
            kept_text=message,
            turn_count=journey.discovery_turn_count,
            turn_budget=JourneyService.DISCOVERY_TURN_BUDGET,
        )
    except QuotaExhaustedError as exc:
        return render_template(
            "partials/_dialogue_turn.html", holding=exc.message, retained_text=message
        )
    except AIUnavailableError:
        # The user's message was not saved; keep it on the page.
        return render_template(
            "partials/_dialogue_turn.html",
            holding=HOLDING_MESSAGE,
            retained_text=message,
        )
    except JourneyNotFoundError:
        abort(404)
    except StateTransitionError:
        return redirect("/journey", code=302)

    session[SESSION_SCORE_KEY] = turn["sufficiency_score"]
    return render_template(
        "partials/_dialogue_turn.html",
        user_message=InputValidator.sanitize(message).strip(),
        ai_response=turn["ai_response"],
        sufficiency_score=turn["sufficiency_score"],
        ready_to_proceed=turn["ready_to_proceed"],
        budget_reached=(
            journey.discovery_turn_count >= JourneyService.DISCOVERY_TURN_BUDGET
        ),
        turn_count=journey.discovery_turn_count,
        turn_budget=JourneyService.DISCOVERY_TURN_BUDGET,
    )


def _summary_from_form():
    return {
        key: request.form.get(key, "")
        for key in ("goal", "motivation", "constraints", "resources")
    }


def _confirm(journey_id, session_id, summary):
    """Run confirm_wish; return (response_or_None). None means success."""
    try:
        JourneyService.confirm_wish(journey_id, session_id, summary)
    except WishAlreadyConfirmedError:
        return redirect("/paths", code=302)
    except JourneyNotFoundError:
        abort(404)
    except StateTransitionError:
        return redirect("/journey", code=302)
    return None


@wish_bp.post("/confirm")
def wish_confirm():
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    journey, redirect_response = _discovery_journey(session_id)
    if redirect_response is not None:
        return redirect_response

    summary = _summary_from_form()
    try:
        InputValidator.validate_wish_text(summary["goal"])
    except ValidationError as exc:
        return render_template(
            "wish_discovery.html",
            log=_log_of(journey),
            turn_count=journey.discovery_turn_count,
            turn_budget=JourneyService.DISCOVERY_TURN_BUDGET,
            error=exc.message,
            summary=summary,
        ), 400
    failure = _confirm(journey.id, session_id, summary)
    if failure is not None:
        return failure
    session.pop(SESSION_SCORE_KEY, None)
    return redirect("/paths", code=302)


@wish_bp.post("/skip")
def wish_skip():
    """End discovery now with whatever has been said so far."""
    session_id = _current_session_id()
    if session_id is None:
        return redirect("/", code=302)
    journey, redirect_response = _discovery_journey(session_id)
    if redirect_response is not None:
        return redirect_response

    summary = _summary_from_form()
    goal = summary.get("goal", "")
    if not goal.strip():
        first_user = next(
            (e["content"] for e in _log_of(journey) if e.get("role") == "user"), None
        )
        summary["goal"] = first_user or "Not yet articulated"
    try:
        failure = _confirm(journey.id, session_id, summary)
    except ValidationError as exc:
        return render_template(
            "wish_discovery.html",
            log=_log_of(journey),
            turn_count=journey.discovery_turn_count,
            turn_budget=JourneyService.DISCOVERY_TURN_BUDGET,
            error=exc.message,
            summary=summary,
        ), 400
    if failure is not None:
        return failure

    score = session.pop(SESSION_SCORE_KEY, None)
    if not isinstance(score, int) or score < SKIP_WARNING_THRESHOLD:
        flash(SKIP_WARNING, "warning")
    return redirect("/paths", code=302)
