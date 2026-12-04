import json
import re

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models.journey import Journey, JourneyStatus, WishRevision
from app.services import ai_service
from app.services.ai_service import ProviderError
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


@pytest.fixture()
def client(app):
    c = app.test_client()
    sid, _ = SessionService.create_session("tester")
    with c.session_transaction() as s:
        s["session_id"] = sid
    c.sid = sid
    return c


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(ai_service.time, "sleep", lambda *_: None)


def _ai(monkeypatch, score=40, ready=False):
    def fake(prompt, model, key, timeout):
        return json.dumps(
            {"ai_response": "Tell me more?", "sufficiency_score": score, "ready_to_proceed": ready}
        )

    monkeypatch.setattr(ai_service, "_call_provider", fake)


def _csrf(client):
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _journey(client):
    return db.session.execute(
        db.select(Journey).where(Journey.session_id == client.sid)
    ).scalar_one()


def test_get_wish_creates_journey_and_renders(client):
    resp = client.get("/wish")
    assert resp.status_code == 200
    assert "Describe your wish" in resp.get_data(as_text=True)
    assert _journey(client).status == JourneyStatus.WISH_DISCOVERY


def test_wish_requires_session(app):
    assert app.test_client().get("/wish").status_code == 302


def test_turn_returns_dialogue_fragment(client, monkeypatch):
    _ai(monkeypatch)
    client.get("/wish")
    resp = client.post(
        "/wish/turn", data={"message": "I want to <b>paint</b>", "csrf_token": _csrf(client)}
    )
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Tell me more?" in html
    assert "I want to paint" in html
    assert "<html" not in html
    assert _journey(client).discovery_turn_count == 1


def test_turn_after_budget_returns_message_without_provider(client, monkeypatch):
    _ai(monkeypatch)
    client.get("/wish")
    token = _csrf(client)
    for _ in range(3):
        assert client.post(
            "/wish/turn", data={"message": "hello", "csrf_token": token}
        ).status_code == 200
    assert _journey(client).discovery_turn_count == 3

    def boom(*a, **k):
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(ai_service, "_call_provider", boom)
    resp = client.post(
        "/wish/turn", data={"message": "extra <b>words</b>", "csrf_token": token}
    )
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "shared enough" in html
    assert 'id="dialogue-status"' in html and 'id="dialogue-form"' in html
    assert "extra &lt;b&gt;words&lt;/b&gt;" in html
    assert "<b>words</b>" not in html
    assert "Turn 3 of 3" in html
    assert _journey(client).discovery_turn_count == 3
    # Page load once the budget is used hides the message form.
    page = client.get("/wish").get_data(as_text=True)
    assert 'action="/wish/turn"' not in page
    assert 'action="/wish/confirm"' in page


def test_turn_requires_csrf(client, monkeypatch):
    _ai(monkeypatch)
    client.get("/wish")
    assert client.post("/wish/turn", data={"message": "hi"}).status_code == 400


def test_ai_unavailable_keeps_text_and_returns_200(client, monkeypatch):
    def boom(*a, **k):
        raise ProviderError(503)

    monkeypatch.setattr(ai_service, "_call_provider", boom)
    client.get("/wish")
    resp = client.post(
        "/wish/turn", data={"message": "my precious words", "csrf_token": _csrf(client)}
    )
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "spirits are quiet" in html
    assert "my precious words" in html
    assert _journey(client).discovery_turn_count == 0


def test_empty_message_is_validation_error(client, monkeypatch):
    _ai(monkeypatch)
    client.get("/wish")
    resp = client.post("/wish/turn", data={"message": "  ", "csrf_token": _csrf(client)})
    assert resp.status_code == 400
    assert "must not be empty" in resp.get_data(as_text=True)


def test_skip_without_turns_creates_revision_and_transitions(client):
    client.get("/wish")
    resp = client.post("/wish/skip", data={"csrf_token": _csrf(client)})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/paths")
    j = _journey(client)
    assert j.status == JourneyStatus.PATH_DISCOVERY
    assert j.original_wish
    revs = db.session.execute(
        db.select(WishRevision).where(WishRevision.journey_id == j.id)
    ).scalars().all()
    assert len(revs) == 1
    with client.session_transaction() as s:
        flashes = dict((c, m) for c, m in s.get("_flashes", []))
    assert "warning" in flashes


def test_skip_after_high_sufficiency_has_no_warning(client, monkeypatch):
    _ai(monkeypatch, score=80)
    client.get("/wish")
    token = _csrf(client)
    client.post("/wish/turn", data={"message": "learn piano", "csrf_token": token})
    resp = client.post("/wish/skip", data={"csrf_token": token})
    assert resp.status_code == 302
    with client.session_transaction() as s:
        assert not s.get("_flashes")
    assert "learn piano" in _journey(client).original_wish


def test_confirm_redirects_to_paths_and_second_confirm_does_not_500(client):
    client.get("/wish")
    token = _csrf(client)
    resp = client.post(
        "/wish/confirm", data={"goal": "run a marathon", "motivation": "health", "csrf_token": token}
    )
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/paths")
    j = _journey(client)
    assert j.original_wish.startswith("Goal: run a marathon")
    again = client.post("/wish/confirm", data={"goal": "other", "csrf_token": token})
    assert again.status_code == 302
    assert _journey(client).original_wish == j.original_wish


def test_confirm_empty_goal_rerenders_with_error(client):
    client.get("/wish")
    resp = client.post("/wish/confirm", data={"goal": "", "csrf_token": _csrf(client)})
    assert resp.status_code == 400
    assert _journey(client).status == JourneyStatus.WISH_DISCOVERY
