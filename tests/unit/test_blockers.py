import json

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.journey import JourneyStatus, WishRevision
from app.models.milestone import Blocker, Milestone, ProgressLog
from app.models.staged import StagedProposal
from app.services.ai_service import AIService
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    ProposalAlreadyAppliedError,
)
from app.services.session_service import SessionService
from app.validators import ValidationError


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


@pytest.fixture()
def setup(sid):
    j = JourneyService.create_journey(sid)
    j.status = JourneyStatus.JOURNEY
    j.original_wish = j.current_wish = "Goal: learn piano"
    m = Milestone(
        journey_id=j.id, title="Scales", description="d", rough_duration="1w",
        order_index=1, depends_on=[],
    )
    db.session.add(m)
    db.session.commit()
    return j, m


def _mock_ai(monkeypatch, changes):
    def fake(prompt, ctx, validator, session_id):
        assert prompt == "journey_coaching"
        data = {"response_text": "Keep going", "proposed_changes": changes}
        return validator(data)

    monkeypatch.setattr(AIService, "call", staticmethod(fake))


def _report(setup, sid, monkeypatch, changes=None):
    j, m = setup
    if changes is None:
        changes = [
            {"type": "ADD_MILESTONE", "data": {"title": "Practice", "description": "x"}},
            {"type": "ADD_BLOCKER", "data": {"milestone_id": str(m.id), "description": "tired"}},
        ]
    _mock_ai(monkeypatch, changes)
    return JourneyService.report_blocker(j.id, sid, m.id, "No time")


def test_report_blocker_stages_proposals_only(setup, sid, monkeypatch):
    j, m = setup
    out = _report(setup, sid, monkeypatch)
    assert db.session.query(Blocker).count() == 1
    assert db.session.query(StagedProposal).count() == 2
    assert db.session.query(Milestone).count() == 1
    assert db.session.query(WishRevision).count() == 0
    assert {p["id"] for p in out["proposals"]} == {
        p.id for p in db.session.query(StagedProposal)
    }
    assert db.session.query(ProgressLog).filter_by(entry_type="BLOCKER_REPORTED").count() == 1


def test_report_blocker_foreign_milestone_is_404(setup, sid, monkeypatch):
    j, m = setup
    other = SessionService.create_session("b")[0]
    _mock_ai(monkeypatch, [])
    with pytest.raises(JourneyNotFoundError):
        JourneyService.report_blocker(j.id, other, m.id, "x")
    with pytest.raises(ValidationError):
        JourneyService.report_blocker(j.id, sid, m.id, "  ")


def test_confirm_applies_once_then_409(setup, sid, monkeypatch):
    j, m = setup
    out = _report(setup, sid, monkeypatch)
    pid = out["proposals"][0]["id"]
    JourneyService.confirm_coaching_change(j.id, sid, pid)
    assert db.session.query(Milestone).count() == 2
    assert db.session.get(StagedProposal, pid).consumed is True
    assert (
        db.session.query(ProgressLog).filter_by(entry_type="COACHING_CHANGE_APPLIED").count() == 1
    )
    with pytest.raises(ProposalAlreadyAppliedError) as exc:
        JourneyService.confirm_coaching_change(j.id, sid, pid)
    assert exc.value.status_code == 409
    assert db.session.query(Milestone).count() == 2


def test_confirm_other_session_is_404(setup, sid, monkeypatch):
    j, m = setup
    pid = _report(setup, sid, monkeypatch)["proposals"][0]["id"]
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.confirm_coaching_change(j.id, other, pid)
    assert db.session.get(StagedProposal, pid).consumed is False


def test_confirm_failure_rolls_back(setup, sid, monkeypatch):
    j, m = setup
    out = _report(
        setup, sid, monkeypatch,
        [{"type": "COMPLETE_MILESTONE", "data": {"milestone_id": str(m.id)}}],
    )
    pid = out["proposals"][0]["id"]
    with pytest.raises(ValidationError):  # note missing
        JourneyService.confirm_coaching_change(j.id, sid, pid)
    assert db.session.get(StagedProposal, pid).consumed is False
    assert db.session.query(ProgressLog).filter_by(entry_type="COACHING_CHANGE_APPLIED").count() == 0


def test_confirm_complete_milestone(setup, sid, monkeypatch):
    j, m = setup
    out = _report(
        setup, sid, monkeypatch,
        [{"type": "COMPLETE_MILESTONE", "data": {"milestone_id": str(m.id), "note": "done"}}],
    )
    JourneyService.confirm_coaching_change(j.id, sid, out["proposals"][0]["id"])
    assert db.session.get(Milestone, m.id).completed is True


def test_resolve_blocker(setup, sid, monkeypatch):
    j, m = setup
    out = _report(setup, sid, monkeypatch, [])
    b = JourneyService.resolve_blocker(j.id, sid, out["blocker_id"])
    assert b.resolved and b.resolved_at is not None
    assert db.session.query(ProgressLog).filter_by(entry_type="BLOCKER_RESOLVED").count() == 1
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.resolve_blocker(j.id, other, out["blocker_id"])
    assert json.loads(db.session.query(ProgressLog).filter_by(entry_type="BLOCKER_RESOLVED").one().entry_data)


def test_confirm_add_blocker(setup, sid, monkeypatch):
    j, m = setup
    out = _report(
        setup, sid, monkeypatch,
        [{"type": "ADD_BLOCKER", "data": {"milestone_id": str(m.id), "description": "tired"}}],
    )
    JourneyService.confirm_coaching_change(j.id, sid, out["proposals"][0]["id"])
    assert db.session.query(Blocker).count() == 2


def test_confirm_revise_wish_via_coaching(setup, sid, monkeypatch):
    j, m = setup
    new_text = "Goal: become a professional jazz saxophonist touring Europe"
    out = _report(
        setup, sid, monkeypatch,
        [{"type": "REVISE_WISH", "data": {"new_wish_text": new_text}}],
    )
    pid = out["proposals"][0]["id"]
    JourneyService.confirm_coaching_change(j.id, sid, pid)
    j = db.session.get(type(j), j.id)
    assert j.original_wish == "Goal: learn piano"
    assert j.current_wish == new_text
    assert j.wish_plan_divergence is True
    assert db.session.query(WishRevision).count() == 1
    assert db.session.get(StagedProposal, pid).consumed is True
    assert db.session.query(ProgressLog).filter_by(entry_type="WISH_REVISED").count() == 1
    assert (
        db.session.query(ProgressLog).filter_by(entry_type="COACHING_CHANGE_APPLIED").count() == 1
    )


def test_confirm_revise_wish_invalid_rolls_back(setup, sid, monkeypatch):
    j, m = setup
    out = _report(
        setup, sid, monkeypatch,
        [{"type": "REVISE_WISH", "data": {"new_wish_text": "   "}}],
    )
    pid = out["proposals"][0]["id"]
    with pytest.raises(ValidationError):
        JourneyService.confirm_coaching_change(j.id, sid, pid)
    assert db.session.get(StagedProposal, pid).consumed is False
    assert db.session.query(WishRevision).count() == 0


def test_revise_wish_unit(setup, sid):
    j, m = setup
    JourneyService.revise_wish(j.id, sid, "Goal: learn piano well")
    j = db.session.get(type(j), j.id)
    assert j.original_wish == "Goal: learn piano"
    assert j.current_wish == "Goal: learn piano well"
    assert j.wish_plan_divergence is False
    assert db.session.query(WishRevision).count() == 1
    JourneyService.revise_wish(j.id, sid, "completely different ambition altogether")
    j = db.session.get(type(j), j.id)
    assert j.wish_plan_divergence is True
    assert j.original_wish == "Goal: learn piano"
    assert db.session.query(WishRevision).count() == 2
    assert db.session.query(ProgressLog).filter_by(entry_type="WISH_REVISED").count() == 2
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.revise_wish(j.id, other, "Goal: x y z")


def test_revise_wish_requires_original_wish(sid):
    j = JourneyService.create_journey(sid)
    with pytest.raises(ValidationError):
        JourneyService.revise_wish(j.id, sid, "Goal: something")


def test_resolve_blocker_twice_is_rejected(setup, sid, monkeypatch):
    j, m = setup
    out = _report(setup, sid, monkeypatch, [])
    JourneyService.resolve_blocker(j.id, sid, out["blocker_id"])
    with pytest.raises(ValidationError):
        JourneyService.resolve_blocker(j.id, sid, out["blocker_id"])
