import logging
import re

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models import UserSession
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


def _csrf(client):
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _post(client, alias):
    return client.post(
        "/invitation", data={"alias": alias, "csrf_token": _csrf(client)}
    )


def test_invitation_shows_token_only_in_readonly_input(app, caplog):
    client = app.test_client()
    with caplog.at_level(logging.DEBUG):
        resp = _post(client, "wanderer")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    m = re.search(r'<input type="text"[^>]*\breadonly\b[^>]*>', html)
    assert m
    tag = m.group(0)
    assert "name=" not in tag
    token = re.search(r'value="https://[^"/]+/return#([0-9a-f]{64})"', tag).group(1)

    # Token appears exactly once in the body, and nowhere in headers or logs.
    assert html.count(token) == 1
    assert token not in str(resp.headers)
    assert token not in caplog.text
    for attr in ("action", "src", "href", "name"):
        assert token not in "".join(re.findall(rf'{attr}="([^"]*)"', html))
    assert "data-" not in html

    # Only the hash is stored, and the session cookie is set immediately.
    row = db.session.query(UserSession).one()
    assert row.alias == "wanderer"
    assert SessionService.resolve_session(token).id == row.id
    with client.session_transaction() as sess:
        assert sess["session_id"] == row.id


def test_invitation_invalid_alias_rejected(app):
    client = app.test_client()
    assert _post(client, "   ").status_code == 400
    assert _post(client, "x" * 65).status_code == 400
    assert db.session.query(UserSession).count() == 0


def test_invitation_sanitizes_alias(app):
    client = app.test_client()
    assert _post(client, "<script>alert(1)</script>Bob").status_code == 200
    assert "<script" not in db.session.query(UserSession).one().alias


def test_invitation_requires_csrf(app):
    resp = app.test_client().post("/invitation", data={"alias": "x"})
    assert resp.status_code == 400
    assert db.session.query(UserSession).count() == 0
