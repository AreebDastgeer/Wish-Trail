"""Database-level behaviour: atomic rollback and cross-session isolation."""

import json

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models.journey import Journey, JourneyStatus
from app.models.milestone import Milestone, ProgressLog
from app.models.staged import StagedMilestones, StagedProposal
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
)
from app.services.session_service import SessionService


@pytest.fixture()
def app(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    flask_app = create_app(cfg)
    limiter.reset()
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.engine.dispose()


def _session(alias):
    sid, _ = SessionService.create_session(alias)
    return sid


def _journey(sid, status, wish="A private wish"):
    j = Journey(session_id=sid, status=status, original_wish=wish, current_wish=wish)
    db.session.add(j)
    db.session.commit()
    return j


MILESTONES = [
    {"title": f"Step {i}", "description": "d", "order_index": i, "depends_on": [i - 1] if i else []}
    for i in range(3)
]


class _CommitFailure(RuntimeError):
    pass


def _failing_commit(*_a, **_k):
    raise _CommitFailure("simulated commit failure")


def test_confirm_milestones_rolls_back_atomically_on_commit_failure(app, monkeypatch):
    sid = _session("a")
    j = _journey(sid, JourneyStatus.COMMITMENT)
    jid = j.id
    db.session.add(StagedMilestones(journey_id=jid, milestones_json=json.dumps(MILESTONES)))
    db.session.commit()

    monkeypatch.setattr(db.session, "commit", _failing_commit)
    with pytest.raises(_CommitFailure):
        JourneyService.confirm_milestones(jid, sid, MILESTONES)
    monkeypatch.undo()

    db.session.expire_all()
    assert db.session.get(Journey, jid).status == JourneyStatus.COMMITMENT
    assert db.session.execute(db.select(Milestone)).first() is None
    # The staged row survives so the user can retry.
    assert db.session.execute(db.select(StagedMilestones)).scalar_one().journey_id == jid


def test_confirm_coaching_change_rolls_back_on_commit_failure(app, monkeypatch):
    sid = _session("a")
    j = _journey(sid, JourneyStatus.JOURNEY)
    jid = j.id
    proposal = StagedProposal(
        journey_id=jid,
        session_id=sid,
        change_type="ADD_MILESTONE",
        change_data=json.dumps({"title": "New step", "description": "d"}),
    )
    db.session.add(proposal)
    db.session.commit()
    pid = proposal.id

    monkeypatch.setattr(db.session, "commit", _failing_commit)
    with pytest.raises(_CommitFailure):
        JourneyService.confirm_coaching_change(jid, sid, str(pid))
    monkeypatch.undo()

    db.session.expire_all()
    assert db.session.get(StagedProposal, pid).consumed is False
    assert db.session.execute(db.select(Milestone)).first() is None
    assert db.session.execute(db.select(ProgressLog)).first() is None


def test_session_b_cannot_read_or_change_session_a_journey(app):
    a, b = _session("a"), _session("b")
    ja = _journey(a, JourneyStatus.JOURNEY)
    _journey(b, JourneyStatus.JOURNEY, wish="B wish")

    assert JourneyNotFoundError.status_code == 404
    with pytest.raises(JourneyNotFoundError):
        JourneyService.get_journey_detail(ja.id, b)
    with pytest.raises(JourneyNotFoundError):
        JourneyService.revise_wish(ja.id, b, "hijacked")
    with pytest.raises(JourneyNotFoundError):
        JourneyService.complete_journey(ja.id, b)

    db.session.expire_all()
    stored = db.session.get(Journey, ja.id)
    assert stored.current_wish == "A private wish"
    assert stored.status == JourneyStatus.JOURNEY


def test_active_journey_and_history_are_scoped_per_session(app):
    a, b, c = _session("a"), _session("b"), _session("c")
    ja = _journey(a, JourneyStatus.JOURNEY)
    jb = _journey(b, JourneyStatus.JOURNEY, wish="B wish")

    assert JourneyService.get_active_journey(a).id == ja.id
    assert JourneyService.get_active_journey(b).id == jb.id
    assert JourneyService.get_active_journey(c) is None
    assert JourneyService.get_journey_history(c) == []
    assert "A private wish" not in json.dumps(
        JourneyService.get_journey_history(b), default=str
    )
