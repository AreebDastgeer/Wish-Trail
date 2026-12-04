import hashlib
import logging
import re
from datetime import timedelta

import pytest
from hypothesis import given, settings, strategies as st

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import UserSession
from app.services.session_service import SessionService, _utcnow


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


def test_token_is_64_hex_and_only_hash_stored(app):
    sid, token = SessionService.create_session("wanderer")
    assert re.fullmatch(r"[0-9a-f]{64}", token)
    row = db.session.get(UserSession, sid)
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token not in (row.alias, row.token_hash)
    assert 89 <= (row.expires_at - _utcnow()).days <= 90


def test_resolve_valid_token(app):
    sid, token = SessionService.create_session("a")
    assert SessionService.resolve_session(token).id == sid


def test_resolve_wrong_token_returns_none(app):
    SessionService.create_session("a")
    assert SessionService.resolve_session("0" * 64) is None
    assert SessionService.resolve_session("") is None
    assert SessionService.resolve_session(None) is None


def test_resolve_expired_returns_none(app):
    sid, token = SessionService.create_session("a")
    db.session.get(UserSession, sid).expires_at = _utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert SessionService.resolve_session(token) is None


def test_touch_updates_last_seen(app):
    sid, _ = SessionService.create_session("a")
    assert db.session.get(UserSession, sid).last_seen_at is None
    before = _utcnow()
    SessionService.touch_session(sid)
    assert db.session.get(UserSession, sid).last_seen_at >= before


def test_token_not_logged(app, caplog):
    with caplog.at_level(logging.DEBUG):
        _, token = SessionService.create_session("a")
        SessionService.resolve_session(token)
    assert token not in caplog.text


@settings(max_examples=25, deadline=None)
@given(st.text(min_size=1, max_size=64))
def test_property_resolve_only_matches_issued_token(tmp_path_factory, alias):
    """**Validates: Requirements 8, 16**"""
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path_factory.mktemp('p') / 't.db'}"
    flask_app = create_app(cfg)
    with flask_app.app_context():
        db.create_all()
        sid, token = SessionService.create_session(alias)
        assert SessionService.resolve_session(token).id == sid
        assert SessionService.resolve_session(token[::-1] if token[::-1] != token else "x") is None
        db.session.remove()
        db.engine.dispose()
