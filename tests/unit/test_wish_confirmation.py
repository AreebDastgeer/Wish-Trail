import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.journey import Journey, JourneyStatus, WishRevision
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    WishAlreadyConfirmedError,
)
from app.services.session_service import SessionService
from app.services.state_machine import StateTransitionError
from app.validators import ValidationError

FIELDS = {
    "goal": "Run a marathon",
    "motivation": "Health",
    "constraints": "Knee injury",
    "resources": "Local running club",
}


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


def test_confirm_wish_sets_fields_revision_and_state(sid):
    j = JourneyService.create_journey(sid)
    out = JourneyService.confirm_wish(j.id, sid, FIELDS)
    assert out.status == JourneyStatus.PATH_DISCOVERY
    for value in FIELDS.values():
        assert value in out.original_wish
    assert out.current_wish == out.original_wish
    revs = db.session.query(WishRevision).filter_by(journey_id=j.id).all()
    assert len(revs) == 1
    assert revs[0].wish_text == out.original_wish


def test_confirm_wish_twice_raises_and_keeps_first(sid):
    j = JourneyService.create_journey(sid)
    JourneyService.confirm_wish(j.id, sid, FIELDS)
    first = db.session.get(Journey, j.id).original_wish
    with pytest.raises(WishAlreadyConfirmedError):
        JourneyService.confirm_wish(j.id, sid, {**FIELDS, "goal": "Something else"})
    db.session.expire_all()
    after = db.session.get(Journey, j.id)
    assert after.original_wish == first
    assert after.status == JourneyStatus.PATH_DISCOVERY
    assert db.session.query(WishRevision).count() == 1


def test_confirm_wish_invalid_goal_changes_nothing(sid):
    j = JourneyService.create_journey(sid)
    with pytest.raises(ValidationError):
        JourneyService.confirm_wish(j.id, sid, {**FIELDS, "goal": "  "})
    db.session.expire_all()
    after = db.session.get(Journey, j.id)
    assert after.original_wish is None
    assert after.status == JourneyStatus.WISH_DISCOVERY
    assert db.session.query(WishRevision).count() == 0


def test_confirm_wish_wrong_state_changes_nothing(sid):
    j = JourneyService.create_journey(sid)
    j.status = JourneyStatus.COMMITMENT
    db.session.commit()
    with pytest.raises(StateTransitionError):
        JourneyService.confirm_wish(j.id, sid, FIELDS)
    db.session.expire_all()
    assert db.session.get(Journey, j.id).original_wish is None
    assert db.session.query(WishRevision).count() == 0


def test_confirm_wish_wrong_session_is_404(sid):
    j = JourneyService.create_journey(sid)
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.confirm_wish(j.id, other, FIELDS)
