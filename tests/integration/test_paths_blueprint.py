import json
import re

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models.journey import Journey, JourneyStatus
from app.models.path import Path, PathStatus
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


_counter = {"n": 0}


def _ai(monkeypatch):
    def fake(prompt, model, key, timeout):
        _counter["n"] += 1
        n = _counter["n"]
        if "ONE path" in prompt:
            return json.dumps({"title": f"Variant{n} route", "description": f"Desc {n}"})
        if "understand one candidate path" in prompt:
            return json.dumps({"answer": "It takes steady effort."})
        return json.dumps(
            {
                "paths": [
                    {
                        "title": f"Alpha{n} one",
                        "description": "d1",
                        "why_distinct": "w",
                    },
                    {
                        "title": f"Beta{n} two",
                        "description": "d2",
                        "why_distinct": "w",
                    },
                ]
            }
        )

    monkeypatch.setattr(ai_service, "_call_provider", fake)


def _csrf(client):
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _post(client, url, **data):
    return client.post(url, data={"csrf_token": _csrf(client), **data})


def _to_paths(client):
    client.get("/wish")
    resp = _post(client, "/wish/skip", goal="Learn to paint")
    assert resp.status_code == 302
    return db.session.execute(
        db.select(Journey).where(Journey.session_id == client.sid)
    ).scalar_one()


def _paths(journey):
    return db.session.execute(
        db.select(Path).where(Path.journey_id == journey.id)
    ).scalars().all()


def test_paths_requires_session(app):
    assert app.test_client().get("/paths").status_code == 302


def test_get_paths_renders_flash_and_lists_non_rejected(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    _post(client, "/paths/generate")
    paths = _paths(journey)
    paths[0].status = PathStatus.REJECTED
    db.session.commit()
    html = client.get("/paths").get_data(as_text=True)
    assert paths[0].title not in html
    assert paths[1].title in html


def test_skip_warning_flash_rendered_on_paths_page(client):
    _to_paths(client)
    html = client.get("/paths").get_data(as_text=True)
    assert "incomplete picture" in html


def test_generate_returns_path_cards(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    resp = _post(client, "/paths/generate")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "<html" not in html
    assert html.count('class="path-card"') == 2
    assert len(_paths(journey)) == 2


def test_accept_redirects_to_commitment(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    _post(client, "/paths/generate")
    path = _paths(journey)[0]
    resp = _post(client, "/paths/accept", path_id=str(path.id))
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/commitment")
    db.session.refresh(journey)
    assert journey.status == JourneyStatus.COMMITMENT


def test_reject_rerenders_list_without_rejected(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    _post(client, "/paths/generate")
    p1, p2 = _paths(journey)
    resp = _post(client, "/paths/reject", path_id=str(p1.id), reason="not for me")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert p1.title not in html
    assert p2.title in html
    db.session.refresh(p1)
    assert p1.status == PathStatus.REJECTED


def test_variant_and_propose_add_paths(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    _post(client, "/paths/generate")
    p1 = _paths(journey)[0]
    resp = _post(client, "/paths/variant", path_id=str(p1.id), modification_request="cheaper")
    assert resp.status_code == 200
    assert 'class="path-card"' in resp.get_data(as_text=True)
    resp = _post(client, "/paths/propose", free_text="Join an art collective")
    assert resp.status_code == 200
    assert len(_paths(journey)) == 4


def test_cap_reached_renders_choice_prompt(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    for _ in range(3):
        _post(client, "/paths/generate")
    assert len(_paths(journey)) == 6
    resp = _post(client, "/paths/generate")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Enough paths have been laid out" in html
    assert "Revisit your wish" in html
    assert len(_paths(journey)) == 6


def test_ai_unavailable_returns_holding_message(client, monkeypatch):
    def boom(*a, **k):
        raise ProviderError(503)

    monkeypatch.setattr(ai_service, "_call_provider", boom)
    _to_paths(client)
    resp = _post(client, "/paths/generate")
    assert resp.status_code == 200
    assert "spirits are quiet" in resp.get_data(as_text=True)


def test_propose_empty_is_validation_error(client, monkeypatch):
    _ai(monkeypatch)
    _to_paths(client)
    resp = _post(client, "/paths/propose", free_text="  ")
    assert resp.status_code == 400
    assert "must not be empty" in resp.get_data(as_text=True)


def test_question_returns_answer(client, monkeypatch):
    _ai(monkeypatch)
    journey = _to_paths(client)
    _post(client, "/paths/generate")
    p1 = _paths(journey)[0]
    resp = _post(client, "/paths/question", path_id=str(p1.id), question="How hard is it?")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "It takes steady effort." in html


def test_unknown_path_is_404(client, monkeypatch):
    _ai(monkeypatch)
    _to_paths(client)
    resp = _post(client, "/paths/accept", path_id="00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


def test_post_requires_csrf(client, monkeypatch):
    _ai(monkeypatch)
    _to_paths(client)
    assert client.post("/paths/generate").status_code == 400


def test_paths_redirects_to_wish_before_confirmation(client):
    client.get("/wish")
    resp = client.get("/paths")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/wish")
