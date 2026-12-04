"""Journey lifecycle operations. Every method enforces session ownership."""

import uuid

from app.extensions import db
from app.models.journey import Journey, JourneyStatus
from app.services.state_machine import AppState, AppStateEngine

TERMINAL_STATUSES = (JourneyStatus.COMPLETED, JourneyStatus.ARCHIVED)


class ActiveJourneyExistsError(Exception):
    """Raised when a session already has a non-terminal journey."""

    def __init__(self, message="An active journey already exists for this session."):
        super().__init__(message)


class JourneyNotFoundError(Exception):
    """Journey missing or owned by another session. Maps to HTTP 404."""

    status_code = 404

    def __init__(self, message="Journey not found."):
        super().__init__(message)


class WishAlreadyConfirmedError(Exception):
    """Raised when confirm_wish is called on a journey whose wish is already set."""

    def __init__(self, message="The wish has already been confirmed."):
        super().__init__(message)


class PathCapReachedError(Exception):
    """Raised when a journey already has the maximum PENDING + ACCEPTED paths."""

    def __init__(
        self,
        message="Enough paths have been laid out. Choose one of them, or revisit your wish.",
    ):
        super().__init__(message)


class MilestoneCycleError(Exception):
    """Raised when milestone dependencies form a cycle or are inconsistent."""

    def __init__(
        self,
        message="Some steps depend on each other in a circle. Reorder them so each step builds on earlier ones.",
    ):
        super().__init__(message)


class DiscoveryBudgetReachedError(Exception):
    """Raised when a journey has used all its wish-discovery turns. No AI call is made."""

    def __init__(
        self,
        message=(
            "You've shared enough for the spirits to see your wish clearly. "
            "Review and confirm your wish below, or skip ahead."
        ),
    ):
        super().__init__(message)
        self.message = message


class ProposalAlreadyAppliedError(Exception):
    """Raised when a coaching proposal was already applied. Maps to HTTP 409."""

    status_code = 409

    def __init__(self, message="This suggestion has already been applied."):
        super().__init__(message)


DEFAULT_MILESTONE_DURATION = "To be estimated"


def _check_acyclic(graph):
    """Kahn's algorithm over {node: [prerequisites]}; raise on a cycle."""
    remaining = {n: set(deps) for n, deps in graph.items()}
    while remaining:
        ready = [n for n, deps in remaining.items() if not deps]
        if not ready:
            raise MilestoneCycleError()
        for n in ready:
            del remaining[n]
        for deps in remaining.values():
            deps.difference_update(ready)


WISH_SUMMARY_FIELDS = ("goal", "motivation", "constraints", "resources")
PATH_CAP = 6
PATH_SIMILARITY_LIMIT = 0.7
# The path-generation schema carries no requirements/challenges/horizon, but the
# Path columns are NOT NULL; these placeholders fill them until a later step.
DEFAULT_PATH_REQUIREMENTS = "To be explored together as you walk this path."
DEFAULT_PATH_CHALLENGES = "To be explored together as you walk this path."
DEFAULT_PATH_HORIZON = "months"


def _title_words(title):
    return {w for w in title.lower().split() if w}


def _jaccard(a, b):
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def _parse_wish_summary(wish_text):
    """Invert the 'Goal: ...\\nMotivation: ...' text built by confirm_wish."""
    fields = {k: "" for k in WISH_SUMMARY_FIELDS}
    current = None
    for line in (wish_text or "").splitlines():
        head, sep, rest = line.partition(":")
        key = head.strip().lower()
        if sep and key in fields:
            current = key
            fields[key] = rest.strip()
        elif current:
            fields[current] = (fields[current] + "\n" + line).strip()
    if not fields["goal"]:
        fields["goal"] = (wish_text or "").strip()
    return fields


def _as_uuid(value):
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


class JourneyService:
    @staticmethod
    def _get_owned(journey_id, session_id) -> Journey:
        """Return the journey if owned by session_id, else raise JourneyNotFoundError."""
        jid, sid = _as_uuid(journey_id), _as_uuid(session_id)
        journey = db.session.get(Journey, jid) if jid is not None else None
        if journey is None or sid is None or journey.session_id != sid:
            raise JourneyNotFoundError()
        return journey

    @staticmethod
    def get_active_journey(session_id):
        """Return the session's non-COMPLETED/ARCHIVED journey, or None."""
        sid = _as_uuid(session_id)
        if sid is None:
            return None
        return db.session.execute(
            db.select(Journey)
            .where(
                Journey.session_id == sid,
                Journey.status.not_in(TERMINAL_STATUSES),
            )
            .order_by(Journey.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    @staticmethod
    def create_journey(session_id) -> Journey:
        if JourneyService.get_active_journey(session_id) is not None:
            raise ActiveJourneyExistsError()
        journey = Journey(
            session_id=_as_uuid(session_id), status=JourneyStatus.WISH_DISCOVERY
        )
        db.session.add(journey)
        db.session.commit()
        return journey

    @staticmethod
    def transition_state(journey_id, session_id, new_state) -> Journey:
        journey = JourneyService._get_owned(journey_id, session_id)
        target = AppStateEngine.transition(journey.status.value, new_state)
        journey.status = JourneyStatus(target.value)
        # Explicit update so updated_at changes even if onupdate resolution is coarse.
        from app.services.session_service import _utcnow

        journey.updated_at = _utcnow()
        db.session.commit()
        return journey

    @staticmethod
    def _finish_journey(journey_id, session_id, target, log_type) -> Journey:
        """Atomically move to a terminal state, log it, and clear staged rows.

        Journey, wish, path, milestone, note and blocker data are retained.
        """
        from app.models.milestone import ProgressLog
        from app.models.staged import StagedMilestones, StagedProposal
        from app.services.session_service import _utcnow

        journey = JourneyService._get_owned(journey_id, session_id)
        # Raises StateTransitionError before any change is made.
        new_state = AppStateEngine.transition(journey.status.value, target)
        journey.status = JourneyStatus(new_state.value)
        journey.updated_at = _utcnow()
        db.session.add(
            ProgressLog(journey_id=journey.id, entry_type=log_type.value)
        )
        db.session.execute(
            db.delete(StagedMilestones).where(StagedMilestones.journey_id == journey.id)
        )
        db.session.execute(
            db.delete(StagedProposal).where(
                StagedProposal.journey_id == journey.id,
                StagedProposal.consumed.is_(False),
            )
        )
        db.session.commit()
        return journey

    @staticmethod
    def complete_journey(journey_id, session_id) -> Journey:
        from app.models.milestone import ProgressLogType

        return JourneyService._finish_journey(
            journey_id, session_id, AppState.COMPLETED, ProgressLogType.JOURNEY_COMPLETED
        )

    @staticmethod
    def archive_journey(journey_id, session_id) -> Journey:
        from app.models.milestone import ProgressLogType

        return JourneyService._finish_journey(
            journey_id, session_id, AppState.ARCHIVED, ProgressLogType.JOURNEY_ARCHIVED
        )

    DISCOVERY_TURN_BUDGET = 3
    SUFFICIENCY_THRESHOLD = 70

    @staticmethod
    def record_discovery_turn(journey_id, session_id, user_message) -> dict:
        """Run one wish-discovery dialogue turn.

        Nothing is persisted if the AI call fails (QuotaExhaustedError or
        AIUnavailableError propagate), so the turn count is unchanged.
        """
        import json

        from app.ai_schemas import validate_wish_discovery_turn
        from app.services.ai_service import AIService
        from app.services.session_service import _utcnow
        from app.validators import InputValidator

        journey = JourneyService._get_owned(journey_id, session_id)
        # Server-side budget guard: no AI or quota work once the budget is used.
        if journey.discovery_turn_count >= JourneyService.DISCOVERY_TURN_BUDGET:
            raise DiscoveryBudgetReachedError()
        message = InputValidator.validate_wish_text(user_message)

        log = json.loads(journey.discovery_log) if journey.discovery_log else []
        log.append({"role": "user", "content": message})
        turn_count = journey.discovery_turn_count + 1

        response = AIService.call(
            "wish_discovery",
            {
                "conversation_history": log,
                "turn_count": turn_count,
                "turn_budget": JourneyService.DISCOVERY_TURN_BUDGET,
            },
            validate_wish_discovery_turn,
            journey.session_id,
        )
        # The model may have rolled back/expired state during the AI call.
        journey = JourneyService._get_owned(journey_id, session_id)

        response = dict(response)
        if (
            turn_count >= JourneyService.DISCOVERY_TURN_BUDGET
            or response["sufficiency_score"] >= JourneyService.SUFFICIENCY_THRESHOLD
        ):
            response["ready_to_proceed"] = True

        log.append({"role": "ai", "content": response["ai_response"]})
        journey.discovery_log = json.dumps(log)
        journey.discovery_turn_count = turn_count
        journey.updated_at = _utcnow()
        db.session.commit()
        return response

    @staticmethod
    def confirm_wish(journey_id, session_id, wish_summary_fields) -> Journey:
        """Confirm the wish at the end of WISH_DISCOVERY.

        Sets original_wish (write-once) and current_wish, inserts the first
        WishRevision and moves to PATH_DISCOVERY in a single commit. Raises
        WishAlreadyConfirmedError if original_wish is already set, and
        ValidationError / StateTransitionError before any change is made.
        """
        from app.models.journey import WishRevision
        from app.services.session_service import _utcnow
        from app.validators import InputValidator, ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        if journey.original_wish is not None:
            raise WishAlreadyConfirmedError()

        if not isinstance(wish_summary_fields, dict):
            raise ValidationError("wish_summary", "wish_summary is required.")
        goal = InputValidator.validate_wish_text(wish_summary_fields.get("goal"))
        parts = [f"Goal: {goal}"]
        for key in WISH_SUMMARY_FIELDS[1:]:
            value = wish_summary_fields.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(
                    f"{key.capitalize()}: {InputValidator.validate_wish_text(value)}"
                )
        wish_text = InputValidator.validate_wish_text("\n".join(parts))

        # Raises StateTransitionError before any change is made.
        new_state = AppStateEngine.transition(journey.status.value, AppState.PATH_DISCOVERY)

        journey.original_wish = wish_text
        journey.current_wish = wish_text
        journey.status = JourneyStatus(new_state.value)
        journey.updated_at = _utcnow()
        db.session.add(WishRevision(journey_id=journey.id, wish_text=wish_text))
        db.session.commit()
        return journey

    @staticmethod
    def generate_paths(journey_id, session_id) -> list:
        """Generate a batch of PENDING paths for the journey's wish.

        Raises PathCapReachedError when PENDING + ACCEPTED paths already number
        PATH_CAP. Items whose titles are too similar (Jaccard > 0.7 on title
        word sets, to an earlier kept item or an existing live path) are dropped
        individually; if none remain nothing is written and an empty list is
        returned (the AI call still counts against the quota). A batch that
        would overflow the cap is truncated to the remaining room.
        """
        from app.ai_schemas import validate_path_generation_tolerant as validate_path_generation
        from app.models.path import Path, PathStatus
        from app.services.ai_service import AIService
        from app.validators import ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        if not journey.current_wish:
            raise ValidationError("wish", "Confirm your wish before exploring paths.")

        live = (
            db.session.execute(
                db.select(Path).where(
                    Path.journey_id == journey.id,
                    Path.status.in_((PathStatus.PENDING, PathStatus.ACCEPTED)),
                )
            )
            .scalars()
            .all()
        )
        if len(live) >= PATH_CAP:
            raise PathCapReachedError()

        wish_summary = _parse_wish_summary(journey.current_wish)
        sid = journey.session_id
        existing_titles = [_title_words(p.title) for p in live]
        wish_text = journey.current_wish
        jid = journey.id

        response = AIService.call(
            "path_generation",
            {"wish_summary": wish_summary},
            validate_path_generation,
            sid,
        )
        # The model may have rolled back/expired state during the AI call.
        journey = JourneyService._get_owned(jid, sid)
        if journey.current_wish != wish_text:
            raise JourneyNotFoundError()

        # Drop only the items too similar to a live path or an already-kept item.
        items = []
        kept_sets = []
        for item in response["paths"]:
            ws = _title_words(item["title"])
            if any(
                _jaccard(ws, o) > PATH_SIMILARITY_LIMIT
                for o in kept_sets + existing_titles
            ):
                continue
            items.append(item)
            kept_sets.append(ws)
        if not items:
            return []

        batch = (
            db.session.execute(
                db.select(db.func.max(Path.generation_batch)).where(
                    Path.journey_id == jid
                )
            ).scalar()
            or 0
        ) + 1
        room = PATH_CAP - len(live)
        new_paths = [
            Path(
                journey_id=jid,
                title=i["title"].strip(),
                description=i["description"].strip(),
                requirements_text=DEFAULT_PATH_REQUIREMENTS,
                challenges_text=DEFAULT_PATH_CHALLENGES,
                time_horizon=DEFAULT_PATH_HORIZON,
                status=PathStatus.PENDING,
                generation_batch=batch,
            )
            for i in items[:room]
        ]
        db.session.add_all(new_paths)
        db.session.commit()
        return new_paths

    @staticmethod
    def _get_owned_path(journey, path_id):
        from app.models.path import Path

        pid = _as_uuid(path_id)
        path = db.session.get(Path, pid) if pid is not None else None
        if path is None or path.journey_id != journey.id:
            raise JourneyNotFoundError("Path not found.")
        return path

    @staticmethod
    def accept_path(journey_id, session_id, path_id) -> Journey:
        """Mark a PENDING path ACCEPTED, set active_path_id, move to COMMITMENT."""
        from app.models.path import PathStatus
        from app.services.session_service import _utcnow
        from app.validators import ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        path = JourneyService._get_owned_path(journey, path_id)
        if path.status != PathStatus.PENDING:
            raise ValidationError("path", "Only a pending path can be accepted.")
        # Raises StateTransitionError before any change is made.
        new_state = AppStateEngine.transition(journey.status.value, AppState.COMMITMENT)
        path.status = PathStatus.ACCEPTED
        journey.active_path_id = path.id
        journey.status = JourneyStatus(new_state.value)
        journey.updated_at = _utcnow()
        db.session.commit()
        return journey

    @staticmethod
    def reject_path(journey_id, session_id, path_id, reason=None):
        """Mark a PENDING path REJECTED, storing the optional reason."""
        from app.models.path import PathStatus
        from app.validators import InputValidator, ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        path = JourneyService._get_owned_path(journey, path_id)
        if path.status != PathStatus.PENDING:
            raise ValidationError("path", "Only a pending path can be rejected.")
        if isinstance(reason, str) and reason.strip():
            reason = InputValidator.validate_wish_text(reason)
        else:
            reason = None
        path.status = PathStatus.REJECTED
        path.rejection_reason = reason
        db.session.commit()
        return path

    @staticmethod
    def _add_single_path(journey_id, session_id, context):
        """Shared flow: cap check, one AI call for a single path, insert PENDING."""
        from app.ai_schemas import validate_single_path_tolerant as validate_single_path
        from app.models.path import Path, PathStatus
        from app.services.ai_service import AIService

        journey = JourneyService._get_owned(journey_id, session_id)
        if not journey.current_wish:
            from app.validators import ValidationError

            raise ValidationError("wish", "Confirm your wish before exploring paths.")
        live_count = db.session.execute(
            db.select(db.func.count())
            .select_from(Path)
            .where(
                Path.journey_id == journey.id,
                Path.status.in_((PathStatus.PENDING, PathStatus.ACCEPTED)),
            )
        ).scalar()
        if live_count >= PATH_CAP:
            raise PathCapReachedError()

        jid, sid, wish_text = journey.id, journey.session_id, journey.current_wish
        ctx = dict(context)
        ctx["wish_summary"] = _parse_wish_summary(wish_text)
        response = AIService.call("single_path", ctx, validate_single_path, sid)
        # The model may have rolled back/expired state during the AI call.
        journey = JourneyService._get_owned(jid, sid)
        if journey.current_wish != wish_text:
            raise JourneyNotFoundError()

        batch = (
            db.session.execute(
                db.select(db.func.max(Path.generation_batch)).where(Path.journey_id == jid)
            ).scalar()
            or 0
        ) + 1
        path = Path(
            journey_id=jid,
            title=response["title"].strip(),
            description=response["description"].strip(),
            requirements_text=DEFAULT_PATH_REQUIREMENTS,
            challenges_text=DEFAULT_PATH_CHALLENGES,
            time_horizon=DEFAULT_PATH_HORIZON,
            status=PathStatus.PENDING,
            generation_batch=batch,
        )
        db.session.add(path)
        db.session.commit()
        return path

    @staticmethod
    def request_path_variant(journey_id, session_id, path_id, modification_request):
        """Ask the AI for a modified variant of a path; added as a new PENDING path."""
        from app.validators import InputValidator

        journey = JourneyService._get_owned(journey_id, session_id)
        original = JourneyService._get_owned_path(journey, path_id)
        request = InputValidator.validate_wish_text(modification_request)
        context = {
            "original_path": {"title": original.title, "description": original.description},
            "modification_request": request,
        }
        return JourneyService._add_single_path(journey_id, session_id, context)

    @staticmethod
    def propose_own_path(journey_id, session_id, free_text):
        """Reformat a user-written path via the AI; added as a new PENDING path."""
        from app.validators import InputValidator

        JourneyService._get_owned(journey_id, session_id)
        text = InputValidator.validate_wish_text(free_text)
        return JourneyService._add_single_path(
            journey_id, session_id, {"free_text": text}
        )

    @staticmethod
    def generate_milestones(journey_id, session_id, revision_feedback=None) -> list[dict]:
        """Ask the AI to propose 3-6 milestones for the active path.

        Performs no database writes (AI Write Gate): the caller stages the
        returned list until the user confirms it.
        """
        from app.ai_schemas import validate_milestone_generation
        from app.models.path import Path
        from app.services.ai_service import AIService
        from app.validators import InputValidator, ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        if not journey.current_wish or journey.active_path_id is None:
            raise ValidationError("path", "Choose a path before planning milestones.")
        path = db.session.get(Path, journey.active_path_id)
        if path is None:
            raise ValidationError("path", "Choose a path before planning milestones.")

        context = {
            "wish_summary": _parse_wish_summary(journey.current_wish),
            "selected_path": {
                "title": path.title,
                "description": path.description,
                "requirements_text": path.requirements_text,
                "challenges_text": path.challenges_text,
            },
        }
        if isinstance(revision_feedback, str) and revision_feedback.strip():
            context["revision_feedback"] = InputValidator.validate_wish_text(
                revision_feedback
            )
        sid = journey.session_id

        response = AIService.call(
            "milestone_generation", context, validate_milestone_generation, sid
        )
        return [
            {
                "title": m["title"].strip(),
                "description": m["description"].strip(),
                "order_index": m["order_index"],
                "depends_on": list(m["depends_on"]),
            }
            for m in response["milestones"]
        ]

    @staticmethod
    def stage_milestones(journey_id, session_id, milestones) -> "StagedMilestones":
        """Upsert the single StagedMilestones row for the journey.

        A new row starts at revision_count 0; each re-stage increments it.
        """
        import json

        from app.models.staged import StagedMilestones

        journey = JourneyService._get_owned(journey_id, session_id)
        row = db.session.execute(
            db.select(StagedMilestones).where(StagedMilestones.journey_id == journey.id)
        ).scalar_one_or_none()
        payload = json.dumps(list(milestones))
        if row is None:
            row = StagedMilestones(
                journey_id=journey.id, milestones_json=payload, revision_count=0
            )
            db.session.add(row)
        else:
            row.milestones_json = payload
            row.revision_count += 1
        db.session.commit()
        return row

    @staticmethod
    def confirm_milestones(journey_id, session_id, milestone_data) -> Journey:
        """AI Write Gate: persist the user-confirmed milestones and enter JOURNEY.

        `depends_on` holds order_index values. The dependency graph must be a
        DAG, otherwise MilestoneCycleError is raised. All Milestone rows, the
        state change and the removal of the staged row happen in one
        transaction; on any failure nothing is persisted.
        """
        from app.ai_schemas import validate_milestone_generation
        from app.models.milestone import Milestone
        from app.models.staged import StagedMilestones
        from app.services.session_service import _utcnow

        journey = JourneyService._get_owned(journey_id, session_id)
        validate_milestone_generation({"milestones": milestone_data})

        indices = [m["order_index"] for m in milestone_data]
        if len(set(indices)) != len(indices):
            raise MilestoneCycleError("Each milestone needs its own position in the plan.")
        known = set(indices)
        for m in milestone_data:
            if not set(m["depends_on"]) <= known:
                raise MilestoneCycleError(
                    "A milestone depends on a step that is not part of the plan."
                )
        _check_acyclic({m["order_index"]: m["depends_on"] for m in milestone_data})

        # Raises StateTransitionError before any change is made.
        new_state = AppStateEngine.transition(journey.status.value, AppState.JOURNEY)

        try:
            for m in milestone_data:
                db.session.add(
                    Milestone(
                        journey_id=journey.id,
                        title=m["title"].strip(),
                        description=m["description"].strip(),
                        rough_duration=(
                            str(m.get("rough_duration") or "").strip()
                            or DEFAULT_MILESTONE_DURATION
                        ),
                        order_index=m["order_index"],
                        depends_on=list(m["depends_on"]),
                    )
                )
            journey.status = JourneyStatus(new_state.value)
            journey.updated_at = _utcnow()
            db.session.execute(
                db.delete(StagedMilestones).where(
                    StagedMilestones.journey_id == journey.id
                )
            )
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return journey

    @staticmethod
    def update_milestone_status(
        journey_id, session_id, milestone_id, status, note=None
    ) -> "Milestone":
        """Mark a milestone completed, recording a note and a journey log entry.

        Only status "completed" is supported; a non-empty note is required.
        The Milestone update, ProgressNote and ProgressLog are committed together.
        """
        import json

        from app.models.milestone import (
            Milestone,
            ProgressLog,
            ProgressLogType,
            ProgressNote,
        )
        from app.services.session_service import _utcnow
        from app.validators import InputValidator, ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        if str(status).strip().lower() != "completed":
            raise ValidationError("status", "Milestone status must be 'completed'.")
        if not isinstance(note, str) or not note.strip():
            raise ValidationError(
                "note", "Add a short note about what you completed."
            )
        note_text = InputValidator.validate_progress_note(note)

        mid = _as_uuid(milestone_id)
        milestone = db.session.get(Milestone, mid) if mid is not None else None
        if milestone is None or milestone.journey_id != journey.id:
            raise JourneyNotFoundError("Milestone not found.")
        if journey.status != JourneyStatus.JOURNEY:
            raise ValidationError(
                "journey", "Progress can only be recorded while the journey is under way."
            )
        if milestone.completed:
            raise ValidationError("milestone", "This milestone is already completed.")

        now = _utcnow()
        milestone.completed = True
        milestone.completed_at = now
        journey.updated_at = now
        db.session.add(ProgressNote(milestone_id=milestone.id, note_text=note_text))
        db.session.add(
            ProgressLog(
                journey_id=journey.id,
                entry_type=ProgressLogType.MILESTONE_COMPLETE.value,
                entry_data=json.dumps({"milestone_id": str(milestone.id)}),
            )
        )
        db.session.commit()
        return milestone

    @staticmethod
    def get_contextual_reentry(session_id) -> dict:
        """Summarise where the user left off on their active journey.

        With no active journey returns {"active_journey": None}.
        """
        from app.models.milestone import Blocker, Milestone, ProgressLog

        journey = JourneyService.get_active_journey(session_id)
        if journey is None:
            return {"active_journey": None}

        last_completed = db.session.execute(
            db.select(Milestone)
            .where(Milestone.journey_id == journey.id, Milestone.completed.is_(True))
            .order_by(Milestone.completed_at.desc(), Milestone.order_index.desc())
            .limit(1)
        ).scalar_one_or_none()
        latest_log = db.session.execute(
            db.select(ProgressLog)
            .where(ProgressLog.journey_id == journey.id)
            .order_by(ProgressLog.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        blocker = db.session.execute(
            db.select(Blocker)
            .join(Milestone, Blocker.milestone_id == Milestone.id)
            .where(Milestone.journey_id == journey.id, Blocker.resolved.is_(False))
            .order_by(Blocker.created_at.asc())
            .limit(1)
        ).scalar_one_or_none()
        return {
            "active_journey": journey,
            "last_completed_milestone": last_completed,
            "latest_progress_log_entry": latest_log,
            "unresolved_blocker": blocker,
        }

    @staticmethod
    def get_journey_history(session_id) -> list[dict]:
        """All journeys for the session, newest first. Empty for unknown sessions."""
        sid = _as_uuid(session_id)
        if sid is None:
            return []
        journeys = (
            db.session.execute(
                db.select(Journey)
                .where(Journey.session_id == sid)
                .order_by(Journey.created_at.desc())
            )
            .scalars()
            .all()
        )
        return [
            {
                "id": j.id,
                "status": j.status,
                "original_wish": (
                    j.original_wish[:100] if j.original_wish is not None else None
                ),
                "created_at": j.created_at,
                "updated_at": j.updated_at,
            }
            for j in journeys
        ]

    @staticmethod
    def get_journey_detail(journey_id, session_id) -> dict:
        """Full journey data. Raises JourneyNotFoundError if not owned."""
        from app.models.journey import WishRevision
        from app.models.milestone import Blocker, Milestone, ProgressNote
        from app.models.path import Path

        journey = JourneyService._get_owned(journey_id, session_id)

        revisions = (
            db.session.execute(
                db.select(WishRevision)
                .where(WishRevision.journey_id == journey.id)
                .order_by(WishRevision.created_at.asc())
            )
            .scalars()
            .all()
        )
        paths = (
            db.session.execute(
                db.select(Path)
                .where(Path.journey_id == journey.id)
                .order_by(Path.created_at.asc())
            )
            .scalars()
            .all()
        )
        milestones = (
            db.session.execute(
                db.select(Milestone)
                .where(Milestone.journey_id == journey.id)
                .order_by(Milestone.order_index.asc())
            )
            .scalars()
            .all()
        )
        ms_ids = [m.id for m in milestones]
        notes_by_ms: dict = {m_id: [] for m_id in ms_ids}
        blockers_by_ms: dict = {m_id: [] for m_id in ms_ids}
        if ms_ids:
            for n in db.session.execute(
                db.select(ProgressNote)
                .where(ProgressNote.milestone_id.in_(ms_ids))
                .order_by(ProgressNote.created_at.asc())
            ).scalars():
                notes_by_ms[n.milestone_id].append(
                    {"id": n.id, "note_text": n.note_text, "created_at": n.created_at}
                )
            for b in db.session.execute(
                db.select(Blocker)
                .where(Blocker.milestone_id.in_(ms_ids))
                .order_by(Blocker.created_at.asc())
            ).scalars():
                blockers_by_ms[b.milestone_id].append(
                    {
                        "id": b.id,
                        "description": b.description,
                        "resolved": b.resolved,
                        "resolved_at": b.resolved_at,
                        "created_at": b.created_at,
                    }
                )

        return {
            "id": journey.id,
            "status": journey.status,
            "original_wish": journey.original_wish,
            "current_wish": journey.current_wish,
            "active_path_id": journey.active_path_id,
            "wish_plan_divergence": journey.wish_plan_divergence,
            "created_at": journey.created_at,
            "updated_at": journey.updated_at,
            "wish_revisions": [
                {
                    "id": r.id,
                    "wish_text": r.wish_text,
                    "revision_reason": r.revision_reason,
                    "created_at": r.created_at,
                }
                for r in revisions
            ],
            "paths": [
                {
                    "id": p.id,
                    "title": p.title,
                    "description": p.description,
                    "requirements_text": p.requirements_text,
                    "challenges_text": p.challenges_text,
                    "time_horizon": p.time_horizon,
                    "status": p.status,
                    "rejection_reason": p.rejection_reason,
                    "created_at": p.created_at,
                }
                for p in paths
            ],
            "milestones": [
                {
                    "id": m.id,
                    "title": m.title,
                    "description": m.description,
                    "rough_duration": m.rough_duration,
                    "order_index": m.order_index,
                    "depends_on": m.depends_on,
                    "completed": m.completed,
                    "completed_at": m.completed_at,
                    "progress_notes": notes_by_ms[m.id],
                    "blockers": blockers_by_ms[m.id],
                }
                for m in milestones
            ],
        }

    @staticmethod
    def _get_owned_milestone(journey, milestone_id):
        from app.models.milestone import Milestone

        mid = _as_uuid(milestone_id)
        milestone = db.session.get(Milestone, mid) if mid is not None else None
        if milestone is None or milestone.journey_id != journey.id:
            raise JourneyNotFoundError("Milestone not found.")
        return milestone

    @staticmethod
    def report_blocker(journey_id, session_id, milestone_id, description) -> dict:
        """Record a blocker, ask the AI for coaching and stage its proposals.

        The blocker is committed before the AI call, so it survives an AI
        failure. Proposed changes are only staged (AI Write Gate); the returned
        dict carries proposal UUIDs, never raw change_type/change_data.
        """
        import json

        from app.ai_schemas import validate_journey_coaching
        from app.models.milestone import (
            Blocker,
            Milestone,
            ProgressLog,
            ProgressLogType,
        )
        from app.models.path import Path
        from app.models.staged import StagedProposal
        from app.services.ai_service import AIService
        from app.validators import InputValidator

        journey = JourneyService._get_owned(journey_id, session_id)
        milestone = JourneyService._get_owned_milestone(journey, milestone_id)
        text = InputValidator.validate_progress_note(description)

        blocker = Blocker(milestone_id=milestone.id, description=text)
        db.session.add(blocker)
        db.session.add(
            ProgressLog(
                journey_id=journey.id,
                entry_type=ProgressLogType.BLOCKER_REPORTED.value,
                entry_data=json.dumps({"milestone_id": str(milestone.id)}),
            )
        )
        db.session.commit()

        jid, sid = journey.id, journey.session_id
        path = (
            db.session.get(Path, journey.active_path_id)
            if journey.active_path_id is not None
            else None
        )
        milestones = (
            db.session.execute(
                db.select(Milestone)
                .where(Milestone.journey_id == jid)
                .order_by(Milestone.order_index.asc())
            )
            .scalars()
            .all()
        )
        context = {
            "journey_context": {
                "current_wish": journey.current_wish or "",
                "path_title": path.title if path is not None else None,
                "milestones": [
                    {
                        "order_index": m.order_index,
                        "title": m.title,
                        "completed": m.completed,
                    }
                    for m in milestones
                ],
            },
            "blocker_description": text,
        }
        response = AIService.call(
            "journey_coaching", context, validate_journey_coaching, sid
        )
        # The model may have rolled back/expired state during the AI call.
        JourneyService._get_owned(jid, sid)

        proposals = []
        for change in response["proposed_changes"]:
            row = StagedProposal(
                id=uuid.uuid4(),
                journey_id=jid,
                session_id=sid,
                change_type=change["type"],
                change_data=json.dumps(change["data"]),
                consumed=False,
            )
            db.session.add(row)
            proposals.append(row)
        db.session.commit()

        return {
            "response_text": response["response_text"],
            "blocker_id": blocker.id,
            "proposals": [
                {"id": p.id, "change_type": p.change_type, "data": json.loads(p.change_data)}
                for p in proposals
            ],
        }

    WISH_DIVERGENCE_THRESHOLD = 0.3

    @staticmethod
    def revise_wish(journey_id, session_id, new_wish_text, commit=True) -> Journey:
        """Revise the wish after it was confirmed.

        original_wish is never modified (write-once); a new WishRevision row is
        appended, current_wish is updated, and wish_plan_divergence is set when
        the word-overlap Jaccard similarity to original_wish is below 0.3. A
        WISH_REVISED ProgressLog entry is written. With commit=False the caller
        owns the transaction.
        """
        import json

        from app.models.journey import WishRevision
        from app.models.milestone import ProgressLog, ProgressLogType
        from app.services.session_service import _utcnow
        from app.validators import InputValidator, ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        if journey.original_wish is None:
            raise ValidationError("wish", "Confirm your wish before revising it.")
        text = InputValidator.validate_wish_text(new_wish_text)

        similarity = _jaccard(
            _title_words(journey.original_wish), _title_words(text)
        )
        diverged = similarity < JourneyService.WISH_DIVERGENCE_THRESHOLD

        db.session.add(WishRevision(journey_id=journey.id, wish_text=text))
        journey.current_wish = text
        if diverged:
            journey.wish_plan_divergence = True
        journey.updated_at = _utcnow()
        db.session.add(
            ProgressLog(
                journey_id=journey.id,
                entry_type=ProgressLogType.WISH_REVISED.value,
                entry_data=json.dumps({"diverged": diverged}),
            )
        )
        if commit:
            db.session.commit()
        return journey

    @staticmethod
    def _apply_coaching_change(journey, change_type, data):
        """Apply one staged change. May commit internally."""
        from app.models.milestone import Blocker, Milestone
        from app.validators import InputValidator, ValidationError

        if not isinstance(data, dict):
            raise ValidationError("proposal", "This suggestion cannot be applied.")

        if change_type == "ADD_MILESTONE":
            existing = (
                db.session.execute(
                    db.select(Milestone.order_index).where(
                        Milestone.journey_id == journey.id
                    )
                )
                .scalars()
                .all()
            )
            deps = data.get("depends_on") or []
            if not isinstance(deps, list) or not all(
                isinstance(d, int) and not isinstance(d, bool) and d in existing
                for d in deps
            ):
                raise ValidationError("proposal", "This suggestion cannot be applied.")
            title = data.get("title")
            description = data.get("description")
            if not isinstance(title, str) or not title.strip():
                raise ValidationError("proposal", "This suggestion cannot be applied.")
            db.session.add(
                Milestone(
                    journey_id=journey.id,
                    title=title.strip()[:200],
                    description=(description or "").strip() if isinstance(description, str) else "",
                    rough_duration=(
                        str(data.get("rough_duration") or "").strip()
                        or DEFAULT_MILESTONE_DURATION
                    )[:100],
                    order_index=(max(existing) + 1) if existing else 1,
                    depends_on=list(deps),
                )
            )
        elif change_type == "COMPLETE_MILESTONE":
            JourneyService.update_milestone_status(
                journey.id,
                journey.session_id,
                data.get("milestone_id"),
                "completed",
                data.get("note"),
            )
        elif change_type == "REVISE_WISH":
            JourneyService.revise_wish(
                journey.id, journey.session_id, data.get("new_wish_text"), commit=False
            )
        elif change_type == "ADD_BLOCKER":
            milestone = JourneyService._get_owned_milestone(
                journey, data.get("milestone_id")
            )
            db.session.add(
                Blocker(
                    milestone_id=milestone.id,
                    description=InputValidator.validate_progress_note(
                        data.get("description")
                    ),
                )
            )
        else:
            raise ValidationError("proposal", "This suggestion cannot be applied.")

    @staticmethod
    def confirm_coaching_change(journey_id, session_id, proposal_id):
        """Apply a staged coaching proposal exactly once (AI Write Gate).

        Raises JourneyNotFoundError (404) for an unknown proposal or one that
        belongs to another session/journey, and ProposalAlreadyAppliedError
        (409) if it was consumed. The change, consumed flag and ProgressLog
        entry are committed together; on failure nothing is persisted.
        """
        import json

        from app.models.milestone import ProgressLog, ProgressLogType
        from app.models.staged import StagedProposal

        journey = JourneyService._get_owned(journey_id, session_id)
        pid = _as_uuid(proposal_id)
        proposal = db.session.get(StagedProposal, pid) if pid is not None else None
        if (
            proposal is None
            or proposal.session_id != journey.session_id
            or proposal.journey_id != journey.id
        ):
            raise JourneyNotFoundError("Suggestion not found.")
        if proposal.consumed:
            raise ProposalAlreadyAppliedError()

        change_type = proposal.change_type
        data = json.loads(proposal.change_data)
        try:
            # Atomic claim: only one concurrent caller can flip consumed.
            claimed = db.session.execute(
                db.update(StagedProposal)
                .where(
                    StagedProposal.id == proposal.id,
                    StagedProposal.consumed.is_(False),
                )
                .values(consumed=True)
            ).rowcount
            if claimed != 1:
                raise ProposalAlreadyAppliedError()
            db.session.add(
                ProgressLog(
                    journey_id=journey.id,
                    entry_type=ProgressLogType.COACHING_CHANGE_APPLIED.value,
                    entry_data=json.dumps(
                        {"proposal_id": str(proposal.id), "change_type": change_type}
                    ),
                )
            )
            JourneyService._apply_coaching_change(journey, change_type, data)
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return db.session.get(StagedProposal, pid)

    @staticmethod
    def resolve_blocker(journey_id, session_id, blocker_id) -> "Blocker":
        """Mark a blocker resolved and log BLOCKER_RESOLVED."""
        import json

        from app.models.milestone import Blocker, ProgressLog, ProgressLogType
        from app.services.session_service import _utcnow
        from app.validators import ValidationError

        journey = JourneyService._get_owned(journey_id, session_id)
        bid = _as_uuid(blocker_id)
        blocker = db.session.get(Blocker, bid) if bid is not None else None
        if blocker is None:
            raise JourneyNotFoundError("Blocker not found.")
        JourneyService._get_owned_milestone(journey, blocker.milestone_id)
        if blocker.resolved:
            raise ValidationError("blocker", "This blocker is already resolved.")

        now = _utcnow()
        blocker.resolved = True
        blocker.resolved_at = now
        journey.updated_at = now
        db.session.add(
            ProgressLog(
                journey_id=journey.id,
                entry_type=ProgressLogType.BLOCKER_RESOLVED.value,
                entry_data=json.dumps({"blocker_id": str(blocker.id)}),
            )
        )
        db.session.commit()
        return blocker
