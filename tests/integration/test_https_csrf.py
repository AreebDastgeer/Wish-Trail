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
