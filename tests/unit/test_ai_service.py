import json
from unittest.mock import patch

import pytest
from sqlalchemy import func, select

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import AICallLog, Journey
from app.services import ai_service
from app.services.ai_quota import QuotaExhaustedError
from app.services.ai_service import AIService, AIUnavailableError, ProviderError
from app.services.session_service import SessionService

OK = json.dumps({"ai_response": "hi", "sufficiency_score": 10, "ready_to_proceed": False})
CTX = {"conversation_history": [], "turn_count": 1}


@pytest.fixture()
def sid(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    cfg.AI_CALLS_PER_SESSION_MAX = 50
    cfg.AI_CALLS_PER_HOUR_MAX = 100
    app = create_app(cfg)
    ctx = app.app_context()
    ctx.push()
    db.create_all()
    session_id, _ = SessionService.create_session("a")
    yield session_id
    db.session.remove()
    db.engine.dispose()
    ctx.pop()


def _logs():
    return db.session.scalar(select(func.count()).select_from(AICallLog))


def _call(sid, validator=None):
    return AIService.call("wish_discovery", CTX, validator, sid)


def test_success_first_attempt(sid):
    with patch.object(ai_service, "_call_provider", return_value=OK) as p, \
            patch.object(ai_service.time, "sleep") as sleep:
        assert _call(sid)["sufficiency_score"] == 10
    assert p.call_count == 1 and _logs() == 1
    sleep.assert_not_called()
    assert "turn 1" in p.call_args[0][0]


def test_two_429_then_success(sid):
    side = [ProviderError(429), ProviderError(429), OK]
    with patch.object(ai_service, "_call_provider", side_effect=side), \
            patch.object(ai_service.time, "sleep") as sleep:
        assert _call(sid)["ai_response"] == "hi"
    assert _logs() == 3
    assert [c.args[0] for c in sleep.call_args_list] == [1, 2]


def test_three_failures_raise_unavailable(sid):
    with patch.object(ai_service, "_call_provider", side_effect=ProviderError(503)) as p, \
            patch.object(ai_service.time, "sleep"):
        with pytest.raises(AIUnavailableError):
            _call(sid)
    assert p.call_count == 3 and _logs() == 3


def test_quota_exhausted_makes_no_provider_call(sid):
    with patch.object(ai_service.QuotaGuard, "check_and_record", side_effect=QuotaExhaustedError()), \
            patch.object(ai_service, "_call_provider") as p:
        with pytest.raises(QuotaExhaustedError):
            _call(sid)
    p.assert_not_called()
    assert _logs() == 0


def test_retry_after_header_respected(sid):
    side = [ProviderError(429, retry_after=5.0), OK]
    with patch.object(ai_service, "_call_provider", side_effect=side), \
            patch.object(ai_service.time, "sleep") as sleep:
        _call(sid)
    sleep.assert_called_once_with(5.0)
    assert _logs() == 2


@pytest.mark.parametrize("status", [400, 403])
def test_no_retry_on_400_403(sid, status):
    with patch.object(ai_service, "_call_provider", side_effect=ProviderError(status)) as p, \
            patch.object(ai_service.time, "sleep"):
        with pytest.raises(AIUnavailableError):
            _call(sid)
    assert p.call_count == 1 and _logs() == 1


def test_timeout_and_bad_json_are_retried(sid):
    side = [ProviderError(None), "not json", OK]
    with patch.object(ai_service, "_call_provider", side_effect=side), \
            patch.object(ai_service.time, "sleep"):
        assert _call(sid)["ai_response"] == "hi"
    assert _logs() == 3


def test_schema_failure_retried_then_unavailable(sid):
    def bad(_data):
        raise ValueError("bad")

    with patch.object(ai_service, "_call_provider", return_value=OK) as p, \
            patch.object(ai_service.time, "sleep"):
        with pytest.raises(AIUnavailableError):
            _call(sid, bad)
    assert p.call_count == 3


def test_does_not_write_app_tables(sid):
    with patch.object(ai_service, "_call_provider", return_value=OK):
        _call(sid)
    assert db.session.scalar(select(func.count()).select_from(Journey)) == 0


def test_invalid_prompt_name_rejected():
    with pytest.raises(ValueError):
        ai_service.render_prompt("../x", {})


def test_failures_are_logged_without_pii(sid, caplog):
    import logging

    from app.ai_schemas import validate_wish_discovery_turn

    secret = "my-very-private-wish-text"
    key = "SECRET-API-KEY-123"
    ai_service.current_app.config["GEMINI_API_KEY"] = key
    bad = json.dumps({"ai_response": secret, "sufficiency_score": "x", "ready_to_proceed": 1})
    ctx = {"conversation_history": [{"role": "user", "content": secret}], "turn_count": 1}
    with patch.object(ai_service, "_call_provider", return_value=bad), \
            patch.object(ai_service.time, "sleep"), \
            caplog.at_level(logging.WARNING):
        with pytest.raises(AIUnavailableError):
            AIService.call("wish_discovery", ctx, validate_wish_discovery_turn, sid)
    text = caplog.text
    assert text.count("schema validation failed") == 3
    assert "attempt=3" in text and "AIUnavailableError raised" in text
    assert "sufficiency_score must be an integer" in text
    prompt = ai_service.render_prompt("wish_discovery", ctx)
    assert secret not in text and key not in text and prompt not in text
    assert str(sid) not in text


def test_validator_return_value_is_used(sid):
    with patch.object(ai_service, "_call_provider", return_value=OK):
        assert _call(sid, lambda d: {"replaced": True}) == {"replaced": True}
