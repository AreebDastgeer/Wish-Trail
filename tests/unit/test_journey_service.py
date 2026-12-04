import uuid

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.journey import JourneyStatus
from app.services.journey_service import (
    ActiveJourneyExistsError,
    JourneyNotFoundError,
    JourneyService,
)
from app.services.session_service import SessionService
from app.services.state_machine import AppState, StateTransitionError


@pytest.fixture()
def app(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    flask_app = create_app(cfg)
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.engine.dispose()


@pytest.fixture()
def sid(app):
    return SessionService.create_session("a")[0]


def test_create_journey_starts_in_wish_discovery(sid):
    j = JourneyService.create_journey(sid)
    assert j.status == JourneyStatus.WISH_DISCOVERY
    assert JourneyService.get_active_journey(sid).id == j.id


def test_get_active_journey_none(sid):
    assert JourneyService.get_active_journey(sid) is None


def test_create_with_active_raises(sid):
    JourneyService.create_journey(sid)
    with pytest.raises(ActiveJourneyExistsError):
        JourneyService.create_journey(sid)


@pytest.mark.parametrize("status", [JourneyStatus.COMPLETED, JourneyStatus.ARCHIVED])
def test_create_after_terminal_succeeds(sid, status):
    j = JourneyService.create_journey(sid)
    j.status = status
    db.session.commit()
    assert JourneyService.get_active_journey(sid) is None
    j2 = JourneyService.create_journey(sid)
    assert j2.id != j.id


def test_other_session_has_independent_active_journey(sid):
    JourneyService.create_journey(sid)
    other = SessionService.create_session("b")[0]
    assert JourneyService.get_active_journey(other) is None
    JourneyService.create_journey(other)


def test_transition_state_valid_updates_status(sid):
    j = JourneyService.create_journey(sid)
    out = JourneyService.transition_state(j.id, sid, AppState.PATH_DISCOVERY)
    assert out.status == JourneyStatus.PATH_DISCOVERY
    assert j.updated_at is not None


def test_transition_state_invalid_raises(sid):
    j = JourneyService.create_journey(sid)
    with pytest.raises(StateTransitionError):
        JourneyService.transition_state(j.id, sid, "COMMITMENT")
    assert j.status == JourneyStatus.WISH_DISCOVERY


def test_transition_state_wrong_session_is_404(sid):
    j = JourneyService.create_journey(sid)
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError) as exc:
        JourneyService.transition_state(j.id, other, AppState.PATH_DISCOVERY)
    assert exc.value.status_code == 404
    assert j.status == JourneyStatus.WISH_DISCOVERY


def test_transition_state_unknown_journey_is_404(sid):
    with pytest.raises(JourneyNotFoundError):
        JourneyService.transition_state(uuid.uuid4(), sid, AppState.PATH_DISCOVERY)
    with pytest.raises(JourneyNotFoundError):
        JourneyService.transition_state("not-a-uuid", sid, AppState.PATH_DISCOVERY)


# ---- Task 5.3: completion and archival ----

from app.models.journey import Journey, WishRevision  # noqa: E402
from app.models.milestone import (  # noqa: E402
    Blocker,
    Milestone,
    ProgressLog,
    ProgressNote,
)
from app.models.path import Path  # noqa: E402
from app.models.staged import StagedMilestones, StagedProposal  # noqa: E402

_DATA_MODELS = (Journey, WishRevision, Path, Milestone, ProgressNote, Blocker)


def _populate_journey(sid):
    j = JourneyService.create_journey(sid)
    j.status = JourneyStatus.JOURNEY
    m = Milestone(
        journey_id=j.id, title="m", description="d", rough_duration="1w", order_index=0
    )
    db.session.add_all(
        [
            WishRevision(journey_id=j.id, wish_text="w"),
            Path(
                journey_id=j.id,
                title="p",
                description="d",
                requirements_text="r",
                challenges_text="c",
                time_horizon="weeks",
            ),
            m,
            StagedMilestones(journey_id=j.id, milestones_json="[]"),
            StagedProposal(
                journey_id=j.id, session_id=j.session_id, change_type="ADD_MILESTONE",
                change_data="{}",
            ),
            StagedProposal(
                journey_id=j.id, session_id=j.session_id, change_type="ADD_BLOCKER",
                change_data="{}", consumed=True,
            ),
        ]
    )
    db.session.flush()
    db.session.add_all(
        [
            ProgressNote(milestone_id=m.id, note_text="n"),
            Blocker(milestone_id=m.id, description="b"),
        ]
    )
    db.session.commit()
    return j


def _counts():
    return [db.session.query(M).count() for M in _DATA_MODELS]


@pytest.mark.parametrize(
    "method,status,log_type",
    [
        ("complete_journey", JourneyStatus.COMPLETED, "JOURNEY_COMPLETED"),
        ("archive_journey", JourneyStatus.ARCHIVED, "JOURNEY_ARCHIVED"),
    ],
)
def test_finish_journey(sid, method, status, log_type):
    j = _populate_journey(sid)
    before = _counts()
    out = getattr(JourneyService, method)(j.id, sid)
    assert out.status == status
    assert (
        db.session.query(ProgressLog)
        .filter_by(journey_id=j.id, entry_type=log_type)
        .count()
        == 1
    )
    assert db.session.query(StagedMilestones).count() == 0
    remaining = db.session.query(StagedProposal).all()
    assert [p.consumed for p in remaining] == [True]
    assert _counts() == before
    assert JourneyService.create_journey(sid).id != j.id
    with pytest.raises(StateTransitionError):
        getattr(JourneyService, method)(j.id, sid)


def test_finish_journey_invalid_state_changes_nothing(sid):
    j = JourneyService.create_journey(sid)
    db.session.add(StagedMilestones(journey_id=j.id, milestones_json="[]"))
    db.session.commit()
    with pytest.raises(StateTransitionError):
        JourneyService.complete_journey(j.id, sid)
    assert db.session.query(StagedMilestones).count() == 1
    assert db.session.query(ProgressLog).count() == 0


def test_finish_journey_wrong_session_is_404(sid):
    j = _populate_journey(sid)
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.archive_journey(j.id, other)
