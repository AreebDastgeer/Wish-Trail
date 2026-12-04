import json
from unittest.mock import patch

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.journey import JourneyStatus
from app.models.milestone import Milestone
from app.models.staged import StagedMilestones
from app.services import ai_service
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    MilestoneCycleError,
)
from app.services.session_service import SessionService
from app.services.state_machine import StateTransitionError


def _ms(deps):
    return [
        {"title": f"Step {i}", "description": f"d{i}", "order_index": i, "depends_on": d}
        for i, d in enumerate(deps)
    ]


@pytest.fixture()
def ctx(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    cfg.AI_CALLS_PER_SESSION_MAX = 100
    cfg.AI_CALLS_PER_HOUR_MAX = 100
    app = create_app(cfg)
    with app.app_context():
        db.create_all()
        sid = SessionService.create_session("a")[0]
        journey = JourneyService.create_journey(sid)
        JourneyService.confirm_wish(journey.id, sid, {"goal": "Learn piano"})
        reply = json.dumps(
            {
                "paths": [
                    {"title": "Study formally", "description": "d", "why_distinct": "x"},
                    {"title": "Build alone", "description": "d", "why_distinct": "x"},
                ]
            }
        )
        with patch.object(ai_service, "_call_provider", return_value=reply):
            paths = JourneyService.generate_paths(journey.id, sid)
        JourneyService.accept_path(journey.id, sid, paths[0].id)
        yield sid, journey.id
        db.session.remove()
        db.engine.dispose()


def _count(model):
    return len(db.session.execute(db.select(model)).scalars().all())


def test_cycle_raises_and_writes_nothing(ctx):
    sid, jid = ctx
    data = _ms([[1], [0], []])
    with pytest.raises(MilestoneCycleError):
        JourneyService.confirm_milestones(jid, sid, data)
    assert _count(Milestone) == 0
    assert JourneyService.get_active_journey(sid).status == JourneyStatus.COMMITMENT


def test_unknown_dependency_rejected(ctx):
    sid, jid = ctx
    with pytest.raises(MilestoneCycleError):
        JourneyService.confirm_milestones(jid, sid, _ms([[], [7], []]))
    assert _count(Milestone) == 0


def test_valid_dag_inserts_all_and_enters_journey(ctx):
    sid, jid = ctx
    JourneyService.stage_milestones(jid, sid, _ms([[], [0], [0, 1]]))
    j = JourneyService.confirm_milestones(jid, sid, _ms([[], [0], [0, 1]]))
    assert j.status == JourneyStatus.JOURNEY
    rows = db.session.execute(
        db.select(Milestone).order_by(Milestone.order_index)
    ).scalars().all()
    assert [r.depends_on for r in rows] == [[], [0], [0, 1]]
    assert all(r.rough_duration for r in rows)
    assert _count(StagedMilestones) == 0


def test_commit_failure_rolls_back_all_rows(ctx):
    sid, jid = ctx
    with patch.object(db.session, "commit", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            JourneyService.confirm_milestones(jid, sid, _ms([[], [0], [1]]))
    assert _count(Milestone) == 0
    assert JourneyService.get_active_journey(sid).status == JourneyStatus.COMMITMENT


def test_stage_upserts_and_counts_revisions(ctx):
    sid, jid = ctx
    first = JourneyService.stage_milestones(jid, sid, _ms([[], [], []]))
    assert first.revision_count == 0
    again = JourneyService.stage_milestones(jid, sid, _ms([[], [0], []]))
    assert again.revision_count == 1
    assert _count(StagedMilestones) == 1


def test_confirm_twice_and_wrong_owner(ctx):
    sid, jid = ctx
    JourneyService.confirm_milestones(jid, sid, _ms([[], [0], [1]]))
    with pytest.raises(StateTransitionError):
        JourneyService.confirm_milestones(jid, sid, _ms([[], [0], [1]]))
    assert _count(Milestone) == 3
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.confirm_milestones(jid, other, _ms([[], [], []]))
