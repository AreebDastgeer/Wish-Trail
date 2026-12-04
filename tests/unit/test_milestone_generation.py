import json
from unittest.mock import patch

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.milestone import Milestone
from app.models.staged import StagedMilestones
from app.services import ai_service
from app.services.ai_service import AIUnavailableError, ProviderError
from app.services.journey_service import JourneyNotFoundError, JourneyService
from app.services.session_service import SessionService
from app.validators import ValidationError


def _reply(n):
    return json.dumps(
        {
            "milestones": [
                {
                    "title": f"Step {i}",
                    "description": f"Do step {i}",
                    "order_index": i,
                    "depends_on": [i - 1] if i else [],
                }
                for i in range(n)
            ]
        }
    )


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
        with patch.object(
            ai_service,
            "_call_provider",
            return_value=json.dumps(
                {
                    "paths": [
                        {"title": "Study formally", "description": "d", "why_distinct": "x"},
                        {"title": "Build alone", "description": "d", "why_distinct": "x"},
                    ]
                }
            ),
        ):
            paths = JourneyService.generate_paths(journey.id, sid)
        JourneyService.accept_path(journey.id, sid, paths[0].id)
        yield sid, journey.id
        db.session.remove()
        db.engine.dispose()


def _count(model):
    return len(db.session.execute(db.select(model)).scalars().all())


def test_returns_3_to_6_dicts_and_writes_nothing(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply(4)):
        out = JourneyService.generate_milestones(jid, sid)
    assert len(out) == 4
    assert all(isinstance(m, dict) for m in out)
    assert out[1] == {
        "title": "Step 1",
        "description": "Do step 1",
        "order_index": 1,
        "depends_on": [0],
    }
    assert _count(Milestone) == 0
    assert _count(StagedMilestones) == 0


def test_second_call_returns_latest_response(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", side_effect=[_reply(3), _reply(5)]):
        first = JourneyService.generate_milestones(jid, sid)
        second = JourneyService.generate_milestones(jid, sid)
    assert (len(first), len(second)) == (3, 5)
    assert _count(Milestone) == 0


def test_feedback_reaches_prompt(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply(3)) as p:
        JourneyService.generate_milestones(jid, sid, "make it shorter")
    assert "make it shorter" in str(p.call_args)


def test_invalid_response_rejected(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply(2)), patch.object(
        ai_service.time, "sleep"
    ):
        with pytest.raises(AIUnavailableError):
            JourneyService.generate_milestones(jid, sid)
    assert _count(Milestone) == 0


def test_provider_failure(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", side_effect=ProviderError(503)), patch.object(
        ai_service.time, "sleep"
    ):
        with pytest.raises(AIUnavailableError):
            JourneyService.generate_milestones(jid, sid)


def test_requires_ownership(ctx):
    _, jid = ctx
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.generate_milestones(jid, other)


def test_requires_chosen_path(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'u.db'}"
    app = create_app(cfg)
    with app.app_context():
        db.create_all()
        sid = SessionService.create_session("a")[0]
        j = JourneyService.create_journey(sid)
        with patch.object(ai_service, "_call_provider") as p:
            with pytest.raises(ValidationError):
                JourneyService.generate_milestones(j.id, sid)
        p.assert_not_called()
        db.session.remove()
        db.engine.dispose()
