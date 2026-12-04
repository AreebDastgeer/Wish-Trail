"""Strict HTTPS CSRF (Referer) behaviour and proxy handling."""

import re

import pytest

from app import create_app
from app.config import DevelopmentConfig, ProductionConfig
from app.extensions import db, limiter

ORIGIN = "https://localhost"


@pytest.fixture()
def app(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    cfg.WTF_CSRF_ENABLED = True
    flask_app = create_app(cfg)
    limiter.reset()
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.engine.dispose()


def _token(client):
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def test_https_post_with_same_origin_referer_succeeds(app):
    client = app.test_client()
    token = _token(client)
    resp = client.post(
        "/invitation",
        base_url=ORIGIN,
        data={"alias": "wanderer", "csrf_token": token},
        headers={"Referer": ORIGIN + "/"},
    )
    assert resp.status_code == 200


def test_https_post_without_referer_is_rejected(app):
    client = app.test_client()
    token = _token(client)
    resp = client.post(
        "/invitation",
        base_url=ORIGIN,
        data={"alias": "wanderer", "csrf_token": token},
    )
    assert resp.status_code == 400


def test_csrf_time_limit_disabled_in_configs():
    assert DevelopmentConfig().WTF_CSRF_TIME_LIMIT is None
    assert ProductionConfig().WTF_CSRF_TIME_LIMIT is None


def test_old_token_still_accepted(app, monkeypatch):
    import itsdangerous.timed as timed
    import time as real_time

    client = app.test_client()
    token = _token(client)

    class _LaterTime:
        @staticmethod
        def time():
            return real_time.time() + 7200

    monkeypatch.setattr(timed, "time", _LaterTime)
    resp = client.post(
        "/invitation",
        base_url=ORIGIN,
        data={"alias": "wanderer", "csrf_token": token},
        headers={"Referer": ORIGIN + "/"},
    )
    assert resp.status_code == 200


def _assert_friendly(resp, token=None):
    body = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert "Refresh the page and try again" in body
    assert "Bad Request" not in body
    assert "Traceback" not in body
    assert "CSRF" not in body
    if token:
        assert token not in body
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_invalid_token_gets_friendly_page(app):
    client = app.test_client()
    _token(client)
    resp = client.post(
        "/invitation",
        base_url=ORIGIN,
        data={"alias": "x", "csrf_token": "bogus-submitted-token"},
        headers={"Referer": ORIGIN + "/"},
    )
    # The submitted token is never echoed. (base.html's meta tag carries the
    # session's own current token, as on every page; that is not a leak.)
    _assert_friendly(resp, "bogus-submitted-token")
    body = resp.get_data(as_text=True)
    assert "<html" in body
    assert 'name="csrf_token"' not in body


def test_missing_token_gets_friendly_page(app):
    resp = app.test_client().post("/invitation", data={"alias": "x"})
    _assert_friendly(resp)


def test_wish_turn_preserves_escaped_text(app):
    client = app.test_client()
    resp = client.post("/wish/turn", data={"message": "<b>my words</b>", "csrf_token": "bad"})
    body = resp.get_data(as_text=True)
    _assert_friendly(resp)
    assert "&lt;b&gt;my words&lt;/b&gt;" in body
    assert "<b>" not in body
    assert 'href="/wish"' in body


def test_wish_turn_fetch_gets_fragment(app):
    client = app.test_client()
    resp = client.post(
        "/wish/turn",
        data={"message": "<b>my words</b>", "csrf_token": "bad"},
        headers={"X-Requested-With": "fetch"},
    )
    body = resp.get_data(as_text=True)
    _assert_friendly(resp)
    assert "<html" not in body
    assert 'id="dialogue-status" data-replace' in body
    assert 'id="dialogue-retry" data-replace' in body
    assert "&lt;b&gt;" in body and "<b>" not in body


def test_referrer_policy_is_same_origin(app):
    resp = app.test_client().get("/", base_url=ORIGIN)
    assert resp.headers["Referrer-Policy"] == "same-origin"


def test_production_trusts_forwarded_proto_host_and_for(tmp_path, monkeypatch):
    monkeypatch.setattr(ProductionConfig, "validate", classmethod(lambda cls: None))
    cfg = ProductionConfig()
    cfg.SECRET_KEY = "x"
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'p.db'}"
    flask_app = create_app(cfg)

    @flask_app.get("/_probe")
    def _probe():
        from flask import request

        return {
            "secure": request.is_secure,
            "host": request.host,
            "ip": request.remote_addr,
        }

    resp = flask_app.test_client().get(
        "/_probe",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "wish-trail.onrender.com",
            "X-Forwarded-For": "203.0.113.7",
        },
    )
    assert resp.get_json() == {
        "secure": True,
        "host": "wish-trail.onrender.com",
        "ip": "203.0.113.7",
    }


def test_development_ignores_forwarded_headers(app):
    @app.get("/_probe")
    def _probe():
        from flask import request

        return {"secure": request.is_secure, "host": request.host}

    resp = app.test_client().get(
        "/_probe",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.example"},
    )
    assert resp.get_json()["secure"] is False
