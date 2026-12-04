"""Task 12.3: page templates extend base, partial wiring, no inline JS."""
import re
from pathlib import Path

import pytest
from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models.journey import Journey, JourneyStatus
from app.models.path import Path as PathModel
from app.services.session_service import SessionService

TEMPLATES = Path(__file__).resolve().parents[2] / "app" / "templates"
PAGES = [p for p in TEMPLATES.glob("*.html") if p.name != "base.html"]
PARTIALS = list((TEMPLATES / "partials").glob("*.html"))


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


def _client_with_journey(app, status):
    sid, _ = SessionService.create_session("tester")
    journey = Journey(session_id=sid, status=status)
    db.session.add(journey)
    db.session.flush()
    path = PathModel(
        journey_id=journey.id, title="T", description="D",
        requirements_text="R", challenges_text="C", time_horizon="weeks",
    )
    db.session.add(path)
    db.session.commit()
    client = app.test_client()
    with client.session_transaction() as s:
        s["session_id"] = sid
    return client


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_page_extends_base(page):
    text = page.read_text(encoding="utf-8")
    first = text.strip().splitlines()[0]
    assert re.match(r'\{%\s*extends\s+"(base|invitation)\.html"\s*%\}', first)


@pytest.mark.parametrize("tpl", PAGES + PARTIALS, ids=lambda p: p.name)
def test_no_inline_script_or_handlers(tpl):
    text = tpl.read_text(encoding="utf-8")
    for m in re.finditer(r"<script\b[^>]*>", text):
        assert "src=" in m.group(0), f"inline script in {tpl.name}"
    assert not re.search(r"\son[a-z]+\s*=", text), f"inline handler in {tpl.name}"


@pytest.mark.parametrize("partial", PARTIALS, ids=lambda p: p.name)
def test_partials_are_fragments(partial):
    text = partial.read_text(encoding="utf-8").lower()
    assert "<html" not in text and "<body" not in text and "extends" not in text


def test_wish_page_wiring(app):
    client = _client_with_journey(app, JourneyStatus.WISH_DISCOVERY)
    html = client.get("/wish").get_data(as_text=True)
    assert re.search(r'action="/wish/turn"[^>]*data-partial-target="#dialogue-turn"', html)
    assert 'id="dialogue-turn"' in html
    assert "I'm ready" in html and 'action="/wish/skip"' in html


def test_paths_page_wiring(app):
    client = _client_with_journey(app, JourneyStatus.PATH_DISCOVERY)
    html = client.get("/paths").get_data(as_text=True)
    assert 'id="path-list"' in html
    for action in ("generate", "propose", "reject", "variant"):
        assert re.search(
            rf'action="/paths/{action}"[^>]*data-partial-target="#path-list"', html
        ), action
    assert re.search(r'action="/paths/question"[^>]*data-partial-target="#answer-', html)
    assert "Requirements: R" in html and "Challenges: C" in html
    # Accepting redirects to another page, so it must be a normal post.
    assert not re.search(r'action="/paths/accept"[^>]*data-partial-target', html)


def _form_tag(html, action):
    return re.search(rf'<form[^>]*action="{re.escape(action)}"[^>]*>', html).group(0)


def test_append_mode_wiring_on_paths(app):
    client = _client_with_journey(app, JourneyStatus.PATH_DISCOVERY)
    html = client.get("/paths").get_data(as_text=True)
    for action in ("generate", "propose", "variant"):
        assert 'data-partial-mode="append"' in _form_tag(html, f"/paths/{action}"), action
    assert "data-partial-mode" not in _form_tag(html, "/paths/reject")
    assert 'id="path-messages"' in html


def test_append_mode_wiring_on_wish(app):
    client = _client_with_journey(app, JourneyStatus.WISH_DISCOVERY)
    html = client.get("/wish").get_data(as_text=True)
    assert 'data-partial-mode="append"' in _form_tag(html, "/wish/turn")
    for el in ("dialogue-status", "dialogue-retry", "turn-counter"):
        assert f'id="{el}"' in html


def test_path_fragments_are_appendable(app):
    client = _client_with_journey(app, JourneyStatus.PATH_DISCOVERY)
    client.get("/paths")
    with client.session_transaction() as s:
        s["csrf_token"] = "x"
    with app.test_request_context():
        from flask import render_template

        frag = render_template("partials/_path_list.html", paths=[], holding="quiet")
        assert frag.count('id="path-messages"') == 1
        assert "path-list" not in frag
        assert "quiet" in frag
        assert "<h1" not in frag and "<h2" not in frag
        empty = render_template("partials/_path_list.html", paths=[])
        assert 'id="path-messages"' in empty and "quiet" not in empty


def test_app_js_has_append_mode():
    js = (TEMPLATES.parent / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert 'data-partial-mode' in js and "appendContent" in js and "data-replace" in js


def test_commitment_page_wiring(app):
    client = _client_with_journey(app, JourneyStatus.COMMITMENT)
    html = client.get("/commitment").get_data(as_text=True)
    assert 'id="milestone-review"' in html
    assert re.search(
        r'action="/commitment/generate-milestones"[^>]*data-partial-target="#milestone-review"',
        html,
    )


def test_returning_page_renders_status_and_date(app):
    client = _client_with_journey(app, JourneyStatus.ARCHIVED)
    html = client.get("/journey/history").get_data(as_text=True)
    assert "archived" in html and re.search(r"\d{4}-\d{2}-\d{2}", html)
    assert "Start a new journey" in html
    assert "JourneyStatus" not in html and "<Journey" not in html


def test_app_js_handles_4xx_fragments():
    js = (TEMPLATES.parent / "static" / "js" / "app.js").read_text(encoding="utf-8")
    assert "text/html" in js and "response.status < 500" in js
