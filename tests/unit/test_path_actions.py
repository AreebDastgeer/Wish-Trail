import json
from unittest.mock import patch

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.journey import JourneyStatus
from app.models.path import Path, PathStatus
from app.services import ai_service
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    PathCapReachedError,
)
from app.services.session_service import SessionService
from app.services.state_machine import StateTransitionError


def _batch(*titles):
    return json.dumps(
        {
            "paths": [
                {"title": t, "description": f"About {t}", "why_distinct": "x"}
                for t in titles
            ]
        }
    )


SINGLE = json.dumps({"title": "Practice with a mentor", "description": "Weekly lessons."})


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
            return_value=_batch("Study formally at university", "Build projects alone"),
        ):
            paths = JourneyService.generate_paths(journey.id, sid)
        yield sid, journey.id, [p.id for p in paths]
        db.session.remove()
        db.engine.dispose()


def _all(jid):
    return db.session.execute(db.select(Path).where(Path.journey_id == jid)).scalars().all()


def test_accept_path_transitions_to_commitment(ctx):
    sid, jid, pids = ctx
    journey = JourneyService.accept_path(jid, sid, pids[0])
    assert journey.status == JourneyStatus.COMMITMENT
    assert journey.active_path_id == pids[0]
    assert db.session.get(Path, pids[0]).status == PathStatus.ACCEPTED


def test_accept_path_twice_fails(ctx):
    sid, jid, pids = ctx
    JourneyService.accept_path(jid, sid, pids[0])
    with pytest.raises(Exception):
        JourneyService.accept_path(jid, sid, pids[1])
    assert db.session.get(Path, pids[1]).status == PathStatus.PENDING


def test_reject_path_sets_status_and_reason(ctx):
    sid, jid, pids = ctx
    path = JourneyService.reject_path(jid, sid, pids[0], "Too costly")
    assert path.status == PathStatus.REJECTED
    assert path.rejection_reason == "Too costly"
    path2 = JourneyService.reject_path(jid, sid, pids[1], None)
    assert path2.status == PathStatus.REJECTED and path2.rejection_reason is None


def test_request_variant_adds_pending_path(ctx):
    sid, jid, pids = ctx
    with patch.object(ai_service, "_call_provider", return_value=SINGLE) as p:
        new = JourneyService.request_path_variant(jid, sid, pids[0], "cheaper please")
    assert new.status == PathStatus.PENDING
    assert "cheaper please" in p.call_args[0][0]
    assert len(_all(jid)) == 3


def test_request_variant_at_cap_raises(ctx):
    sid, jid, pids = ctx
    with patch.object(
        ai_service,
        "_call_provider",
        side_effect=[_batch("Alpha one", "Beta two"), _batch("Gamma three", "Delta four")],
    ):
        JourneyService.generate_paths(jid, sid)
        JourneyService.generate_paths(jid, sid)
    assert len(_all(jid)) == 6
    with patch.object(ai_service, "_call_provider") as p:
        with pytest.raises(PathCapReachedError):
            JourneyService.request_path_variant(jid, sid, pids[0], "change")
        with pytest.raises(PathCapReachedError):
            JourneyService.propose_own_path(jid, sid, "my idea")
    p.assert_not_called()


def test_propose_own_path_has_all_fields(ctx):
    sid, jid, _ = ctx
    with patch.object(ai_service, "_call_provider", return_value=SINGLE):
        path = JourneyService.propose_own_path(jid, sid, "I would take lessons")
    assert path.status == PathStatus.PENDING
    for field in ("title", "description", "requirements_text", "challenges_text", "time_horizon"):
        assert getattr(path, field)
    assert path.generation_batch >= 1


def test_ownership_enforced(ctx):
    sid, jid, pids = ctx
    other = SessionService.create_session("b")[0]
    for call in (
        lambda: JourneyService.accept_path(jid, other, pids[0]),
        lambda: JourneyService.reject_path(jid, other, pids[0], "x"),
        lambda: JourneyService.request_path_variant(jid, other, pids[0], "x"),
        lambda: JourneyService.propose_own_path(jid, other, "x"),
    ):
        with pytest.raises(JourneyNotFoundError):
            call()
    assert db.session.get(Path, pids[0]).status == PathStatus.PENDING
