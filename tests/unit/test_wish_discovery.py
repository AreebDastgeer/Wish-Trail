import json
from unittest.mock import patch

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import AICallLog
from app.models.journey import Journey
from app.services import ai_service
from app.services.ai_service import AIUnavailableError, ProviderError
from app.services.journey_service import (
    DiscoveryBudgetReachedError,
    JourneyNotFoundError,
    JourneyService,
)
from app.services.session_service import SessionService
from app.validators import ValidationError


def _reply(score=10, ready=False):
    return json.dumps(
        {"ai_response": "Tell me more?", "sufficiency_score": score, "ready_to_proceed": ready}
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
        yield sid, journey.id
        db.session.remove()
        db.engine.dispose()


def _log(jid):
    j = db.session.get(Journey, jid)
    return json.loads(j.discovery_log or "[]"), j.discovery_turn_count


def test_log_grows_by_two_per_turn(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply()):
        for n in (1, 2):
            out = JourneyService.record_discovery_turn(jid, sid, f"msg {n}")
            log, count = _log(jid)
            assert len(log) == 2 * n and count == n
    assert out["ready_to_proceed"] is False
    assert log[-2] == {"role": "user", "content": "msg 2"}
    assert log[-1]["role"] == "ai"


def test_ready_after_three_turns_regardless_of_score(ctx):
    sid, jid = ctx
    assert JourneyService.DISCOVERY_TURN_BUDGET == 3
    with patch.object(ai_service, "_call_provider", return_value=_reply(score=0)):
        results = [
            JourneyService.record_discovery_turn(jid, sid, f"m{n}")["ready_to_proceed"]
            for n in range(3)
        ]
    assert results == [False] * 2 + [True]


def test_fourth_turn_raises_without_provider_or_quota_row(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply()):
        for n in range(3):
            JourneyService.record_discovery_turn(jid, sid, f"m{n}")
    before = _log(jid)
    rows = db.session.query(AICallLog).count()
    with patch.object(ai_service, "_call_provider") as p:
        with pytest.raises(DiscoveryBudgetReachedError):
            JourneyService.record_discovery_turn(jid, sid, "one more")
    p.assert_not_called()
    assert _log(jid) == before
    assert db.session.query(AICallLog).count() == rows == 3


def test_high_sufficiency_sets_ready_even_if_model_says_false(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply(score=70)):
        assert JourneyService.record_discovery_turn(jid, sid, "x")["ready_to_proceed"] is True


def test_ai_unavailable_does_not_mutate_state(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=_reply()):
        JourneyService.record_discovery_turn(jid, sid, "first")
    before = _log(jid)
    with patch.object(ai_service, "_call_provider", side_effect=ProviderError(503)), \
            patch.object(ai_service.time, "sleep"):
        with pytest.raises(AIUnavailableError):
            JourneyService.record_discovery_turn(jid, sid, "second")
    assert _log(jid) == before


def test_other_session_gets_not_found(ctx):
    _, jid = ctx
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.record_discovery_turn(jid, other, "hi")


def test_empty_message_rejected_without_ai_call(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider") as p:
        with pytest.raises(ValidationError):
            JourneyService.record_discovery_turn(jid, sid, "   ")
    p.assert_not_called()
