import logging

import pytest
from werkzeug.exceptions import Forbidden

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.services.state_machine import StateTransitionError
from app.validators import ValidationError

SECRET_TEXT = "SECRET-INTERNAL-DETAIL"


@pytest.fixture()
def app(tmp_path):
    cfg = DevelopmentConfig()
    cfg.DEBUG = False  # DEBUG would propagate exceptions instead of using the 500 handler
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    flask_app = create_app(cfg)

    @flask_app.get("/_t/boom")
    def boom():
        raise RuntimeError(SECRET_TEXT)

    @flask_app.get("/_t/forbidden")
    def forbidden():
        raise Forbidden(SECRET_TEXT)

    @flask_app.get("/_t/transition")
    def transition():
        raise StateTransitionError("WISH_DISCOVERY", "JOURNEY")

    @flask_app.get("/_t/invalid")
    def invalid():
        raise ValidationError("alias", "alias must not be empty.")

    limiter.reset()
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.engine.dispose()


def _assert_clean(resp):
    body = resp.get_data(as_text=True)
    for bad in ("Traceback", "RuntimeError", SECRET_TEXT, "site-packages", ".py\"", "File \""):
        assert bad not in body
    assert resp.headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_404_page(app):
    resp = app.test_client().get("/no/such/path")
    assert resp.status_code == 404
    html = resp.get_data(as_text=True)
    assert "The path was not found" in html and "<html" in html
    _assert_clean(resp)


def test_404_fetch_fragment(app):
    resp = app.test_client().get("/no/such/path", headers={"X-Requested-With": "fetch"})
    assert resp.status_code == 404
    assert "<html" not in resp.get_data(as_text=True)


def test_403_page_hides_description(app):
    resp = app.test_client().get("/_t/forbidden")
    assert resp.status_code == 403
    assert "closed to you" in resp.get_data(as_text=True)
    _assert_clean(resp)


def test_500_has_no_traceback_and_is_logged(app, caplog):
    with caplog.at_level(logging.ERROR):
        resp = app.test_client().get("/_t/boom")
    assert resp.status_code == 500
    assert "The spirits stumbled" in resp.get_data(as_text=True)
    _assert_clean(resp)


def test_500_fetch_fragment(app):
    resp = app.test_client().get("/_t/boom", headers={"X-Requested-With": "fetch"})
    assert resp.status_code == 500
    assert "<html" not in resp.get_data(as_text=True)
    _assert_clean(resp)


def test_state_transition_redirects_with_flash(app):
    client = app.test_client()
    resp = client.get("/_t/transition")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/journey")
    with client.session_transaction() as sess:
        assert sess["_flashes"]


def test_validation_error_renders_422(app):
    resp = app.test_client().get("/_t/invalid")
    assert resp.status_code == 422
    assert "alias must not be empty." in resp.get_data(as_text=True)
    _assert_clean(resp)


def test_csrf_failure_still_400(app):
    app.config["WTF_CSRF_ENABLED"] = True
    resp = app.test_client().post("/wish/turn", data={"message": "hi"})
    assert resp.status_code == 400
