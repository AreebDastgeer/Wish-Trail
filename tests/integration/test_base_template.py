"""Base template: viewport, CSS, hidden loading overlay, flash messages (Task 12.1)."""
import pytest
from flask import flash, render_template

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


def test_base_structure(app):
    html = app.test_client().get("/").get_data(as_text=True)
    assert html.lstrip().lower().startswith("<!doctype html>")
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in html
    assert 'name="csrf-token"' in html
    assert "css/main.css" in html
    assert 'id="loading-overlay"' in html
    assert 'aria-live="polite"' in html and 'aria-label="Processing"' in html
    assert "loading-spinner" in html
    assert "js/app.js" in html
    # Overlay is hidden by default: never rendered with the active class.
    assert "is-active" not in html


def test_flash_messages_render_only_when_populated(app):
    client = app.test_client()
    assert 'id="flash-messages"' not in client.get("/").get_data(as_text=True)
    with app.test_request_context("/"):
        flash("Please go back a step.", "warning")
        html = render_template("base.html")
    assert 'class="flash-warning"' in html
    assert "Please go back a step." in html
