from datetime import timedelta
from unittest.mock import patch

import pytest
from hypothesis import given, settings, strategies as st
from sqlalchemy import func, select

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import AICallLog
from app.services import ai_quota
from app.services.ai_quota import QuotaExhaustedError, QuotaGuard
from app.services.session_service import SessionService


def _make_app(tmp_path, session_max, hour_max):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    cfg.AI_CALLS_PER_SESSION_MAX = session_max
    cfg.AI_CALLS_PER_HOUR_MAX = hour_max
    return create_app(cfg)


@pytest.fixture()
def make_ctx(tmp_path):
    ctxs = []

    def factory(session_max=3, hour_max=100):
        flask_app = _make_app(tmp_path, session_max, hour_max)
        ctx = flask_app.app_context()
        ctx.push()
        db.create_all()
        ctxs.append(ctx)
        return flask_app

    yield factory
    for ctx in ctxs:
        db.session.remove()
        db.engine.dispose()
        ctx.pop()


def _count():
    return db.session.scalar(select(func.count()).select_from(AICallLog))


def test_session_limit_fourth_call_raises(make_ctx):
    make_ctx(session_max=3)
    sid, _ = SessionService.create_session("a")
    for _ in range(3):
        QuotaGuard.check_and_record(sid)
    with pytest.raises(QuotaExhaustedError) as exc:
        QuotaGuard.check_and_record(sid)
    assert exc.value.message
    assert _count() == 3


def test_hour_limit_applies_across_sessions_and_resets(make_ctx):
    make_ctx(session_max=10, hour_max=2)
    s1, _ = SessionService.create_session("a")
    s2, _ = SessionService.create_session("b")
    s3, _ = SessionService.create_session("c")
    QuotaGuard.check_and_record(s1)
    QuotaGuard.check_and_record(s2)
    with pytest.raises(QuotaExhaustedError):
        QuotaGuard.check_and_record(s3)

    real = ai_quota._utcnow
    with patch.object(ai_quota, "_utcnow", lambda: real() + timedelta(hours=1, seconds=1)):
        QuotaGuard.check_and_record(s3)
    assert _count() == 3


def test_record_attempt_ignores_limits(make_ctx):
    make_ctx(session_max=1, hour_max=1)
    sid, _ = SessionService.create_session("a")
    for _ in range(3):
        QuotaGuard.record_attempt(sid)
    assert _count() == 3
    with pytest.raises(QuotaExhaustedError):
        QuotaGuard.check_and_record(sid)


@settings(max_examples=15, deadline=None)
@given(limit=st.integers(1, 6), extra=st.integers(1, 3))
def test_property_never_exceeds_session_limit(tmp_path_factory, limit, extra):
    flask_app = _make_app(tmp_path_factory.mktemp("q"), limit, 1000)
    with flask_app.app_context():
        db.create_all()
        sid, _ = SessionService.create_session("a")
        raised = 0
        for _ in range(limit + extra):
            try:
                QuotaGuard.check_and_record(sid)
            except QuotaExhaustedError:
                raised += 1
        assert raised == extra
        assert _count() == limit
        db.session.remove()
        db.engine.dispose()
