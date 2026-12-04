import re
from datetime import timedelta

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models import UserSession
from app.services.session_service import SessionService, _utcnow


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


def _csrf(client):
    html = client.get("/return").get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def _verify(client, token, csrf=None):
    headers = {"X-CSRFToken": csrf if csrf is not None else _csrf(client)}
    return client.post("/return/verify", json={"token": token}, headers=headers)


def test_landing_renders(app):
    resp = app.test_client().get("/")
    assert resp.status_code == 200


def test_recovery_page_has_no_inline_script(app):
    html = app.test_client().get("/return").get_data(as_text=True)
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I)
    assert scripts, "recovery page must load recovery.js"
    for attrs, body in scripts:
        assert "src=" in attrs
        assert body.strip() == ""
    assert "static/js/recovery.js" in html


def test_valid_token_redirects_and_sets_session(app):
    sid, token = SessionService.create_session("wanderer")
    client = app.test_client()
    before = db.session.get(UserSession, sid).last_seen_at
    resp = _verify(client, token)
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/journey")
    with client.session_transaction() as sess:
        assert sess["session_id"] == sid
    db.session.expire_all()
    assert db.session.get(UserSession, sid).last_seen_at != before


def test_invalid_token_returns_404(app):
    client = app.test_client()
    assert _verify(client, "0" * 64).status_code == 404
    assert _verify(client, None).status_code == 404
    with client.session_transaction() as sess:
        assert "session_id" not in sess


def test_expired_token_returns_404(app):
    sid, token = SessionService.create_session("old")
    row = db.session.get(UserSession, sid)
    row.expires_at = _utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert _verify(app.test_client(), token).status_code == 404


def test_verify_without_csrf_token_rejected(app):
    _, token = SessionService.create_session("x")
    client = app.test_client()
    resp = client.post("/return/verify", json={"token": token})
    assert resp.status_code == 400
    with client.session_transaction() as sess:
        assert "session_id" not in sess


def test_verify_is_rate_limited(app):
    client = app.test_client()
    csrf = _csrf(client)
    codes = [_verify(client, "bad", csrf).status_code for _ in range(21)]
    assert codes[:20] == [404] * 20
    assert codes[20] == 429
