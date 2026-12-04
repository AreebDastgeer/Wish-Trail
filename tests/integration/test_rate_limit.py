import re

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter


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


def _hit(client, token, n, headers=None):
    resp = None
    for _ in range(n):
        resp = client.post(
            "/wish/turn", data={"message": "hi", "csrf_token": token}, headers=headers or {}
        )
    return resp


def test_eleventh_turn_returns_html_429(app):
    client = app.test_client()
    token = _csrf(client)
    assert _hit(client, token, 10).status_code != 429
    resp = _hit(client, token, 1)
    assert resp.status_code == 429
    assert resp.mimetype == "text/html"
    html = resp.get_data(as_text=True)
    assert "<html" in html
    assert re.search(r"wait about <strong>\d+ (second|minute)s?</strong>", html)
    assert 1 <= int(resp.headers["Retry-After"]) <= 61


def test_fetch_request_gets_fragment(app):
    client = app.test_client()
    token = _csrf(client)
    resp = _hit(client, token, 11, headers={"X-Requested-With": "fetch"})
    assert resp.status_code == 429
    assert resp.mimetype == "text/html"
    html = resp.get_data(as_text=True)
    assert "<html" not in html
    assert "Please wait about" in html


@pytest.mark.parametrize(
    "rule,expected",
    [
        ("/wish/turn", "10 per 1 minute"),
        ("/paths/generate", "5 per 1 minute"),
        ("/paths/variant", "5 per 1 minute"),
        ("/journey/blocker/report", "10 per 1 minute"),
        ("/return/verify", "20 per 1 minute"),
        ("/commitment/generate-milestones", "5 per 1 minute"),
    ],
)
def test_configured_limits(app, rule, expected):
    endpoint = app.url_map.bind("localhost").match(rule, method="POST")[0]
    view = app.view_functions[endpoint]
    limits = limiter.limit_manager.decorated_limits(
        f"{view.__module__}.{view.__name__}.{view.__name__}"
    )
    assert limits, f"no limit registered for {rule}"
    assert str(limits[0].limit) == expected
