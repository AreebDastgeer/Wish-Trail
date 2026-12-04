"""Security headers / CSP (task 13.5). Validates: Requirements 16."""

import re
from pathlib import Path

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter

CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'"
EXPECTED = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
APP_DIR = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture()
def client(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    flask_app = create_app(cfg)
    flask_app.config["TESTING"] = True
    limiter.reset()
    with flask_app.app_context():
        db.create_all()
    return flask_app.test_client()


def _assert_headers(resp):
    for name, value in EXPECTED.items():
        assert resp.headers.get(name) == value, name


def test_ok_response_has_headers(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    _assert_headers(resp)


def test_landing_page_has_headers(client):
    _assert_headers(client.get("/"))


def test_404_has_headers(client):
    resp = client.get("/no-such-page")
    assert resp.status_code == 404
    _assert_headers(resp)


def test_redirect_has_headers(client):
    # Flask redirects /health/ -> not applicable; use strict-slash redirect.
    resp = client.get("/wish", follow_redirects=False)
    if resp.status_code not in (301, 302, 308):
        resp = client.get("/journey", follow_redirects=False)
    _assert_headers(resp)


def test_error_response_has_headers(client):
    # POST without CSRF token -> 400 error response.
    resp = client.post("/wish/turn", json={})
    assert resp.status_code >= 400
    _assert_headers(resp)


def test_script_src_has_no_unsafe_inline():
    script_src = [d.strip() for d in CSP.split(";") if d.strip().startswith("script-src")]
    assert script_src == ["script-src 'self'"]


def test_no_inline_scripts_in_templates():
    pat = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.I)
    for path in (APP_DIR / "templates").rglob("*.html"):
        assert not pat.search(path.read_text(encoding="utf-8")), path


def test_js_has_no_dangerous_apis():
    pat = re.compile(r"\beval\s*\(|innerHTML|document\.write")
    for path in (APP_DIR / "static" / "js").glob("*.js"):
        assert not pat.search(path.read_text(encoding="utf-8")), path


def test_base_template_has_csrf_meta():
    text = (APP_DIR / "templates" / "base.html").read_text(encoding="utf-8")
    assert '<meta name="csrf-token" content="{{ csrf_token() }}">' in text
