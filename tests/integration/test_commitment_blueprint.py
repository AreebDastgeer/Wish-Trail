import json
import re

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models.journey import Journey, JourneyStatus
from app.models.milestone import Milestone
from app.models.path import Path
from app.models.staged import StagedMilestones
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


@pytest.fixture()
def ai_calls(monkeypatch):
    calls = []

    def fake(prompt, model, key, timeout):
        calls.append(prompt)
        n = len(calls)
        return json.dumps(
            {
                "milestones": [
                    {
                        "title": f"Round{n} step {i}",
                        "description": "do it",
                        "order_index": i,
                        "depends_on": [i - 1] if i else [],
                    }
                    for i in range(3)
                ]
            }
        )

    monkeypatch.setattr(ai_service, "_call_provider", fake)
    return calls


def _csrf(client):
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _post(client, url, **data):
    return client.post(url, data={"csrf_token": _csrf(client), **data})


def _to_commitment(client):
    """Drive a journey to COMMITMENT with an accepted path (no AI needed)."""
    client.get("/wish")
    assert _post(client, "/wish/skip", goal="Learn to paint").status_code == 302
    journey = db.session.execute(
        db.select(Journey).where(Journey.session_id == client.sid)
    ).scalar_one()
    path = Path(
        journey_id=journey.id,
        title="Studio route",
        description="Paint daily",
        requirements_text="Brushes",
        challenges_text="Time",
        time_horizon="3 months",
    )
    db.session.add(path)
    db.session.commit()
    resp = _post(client, "/paths/accept", path_id=str(path.id))
    assert resp.status_code == 302
    db.session.refresh(journey)
    assert journey.status == JourneyStatus.COMMITMENT
    return journey


def _staged(journey):
    db.session.expire_all()
    return db.session.execute(
        db.select(StagedMilestones).where(StagedMilestones.journey_id == journey.id)
    ).scalar_one_or_none()


def _milestone_count(journey):
    return len(
        db.session.execute(
            db.select(Milestone).where(Milestone.journey_id == journey.id)
        ).scalars().all()
    )


def test_get_commitment_renders_selected_path(client):
    _to_commitment(client)
    html = client.get("/commitment").get_data(as_text=True)
    assert "Studio route" in html
    assert "Plan my milestones" in html


def test_commitment_redirects_when_not_in_commitment(client):
    client.get("/wish")
    resp = client.get("/commitment")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/wish")


def test_commitment_requires_session(app):
    assert app.test_client().get("/commitment").status_code == 302


def test_generate_stages_milestones_without_persisting(client, ai_calls):
    journey = _to_commitment(client)
    resp = _post(client, "/commitment/generate-milestones")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Round1 step 0" in html
    assert _staged(journey).revision_count == 0
    assert _milestone_count(journey) == 0


def test_three_revisions_succeed_and_fourth_rejected_before_ai(client, ai_calls):
    journey = _to_commitment(client)
    _post(client, "/commitment/generate-milestones")
    for n in (2, 3, 4):
        resp = _post(client, "/commitment/revise-milestones", feedback="shorter")
        assert resp.status_code == 200
        assert f"Round{n} step 0" in resp.get_data(as_text=True)
    assert _staged(journey).revision_count == 3
    assert len(ai_calls) == 4

    resp = _post(client, "/commitment/revise-milestones", feedback="again")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "reshaped as many times" in html
    assert "Round4 step 0" in html
    assert len(ai_calls) == 4
    assert _staged(journey).revision_count == 3


def test_revise_without_staged_row_is_404(client, ai_calls):
    _to_commitment(client)
    resp = _post(client, "/commitment/revise-milestones", feedback="x")
    assert resp.status_code == 404
    assert ai_calls == []


def test_accept_without_staged_row_is_404(client, ai_calls):
    journey = _to_commitment(client)
    assert _post(client, "/commitment/accept-milestones").status_code == 404
    assert _milestone_count(journey) == 0


def test_accept_confirms_milestones_and_clears_staging(client, ai_calls):
    journey = _to_commitment(client)
    _post(client, "/commitment/generate-milestones")
    assert _milestone_count(journey) == 0
    resp = _post(client, "/commitment/accept-milestones")
    assert resp.status_code == 200
    assert "recovery link" in resp.get_data(as_text=True)
    db.session.refresh(journey)
    assert journey.status == JourneyStatus.JOURNEY
    assert _milestone_count(journey) == 3
    assert _staged(journey) is None


def test_ai_unavailable_returns_holding_message(client, monkeypatch):
    def boom(*a, **k):
        raise ProviderError(503)

    monkeypatch.setattr(ai_service, "_call_provider", boom)
    journey = _to_commitment(client)
    resp = _post(client, "/commitment/generate-milestones")
    assert resp.status_code == 200
    assert "spirits are quiet" in resp.get_data(as_text=True)
    assert _staged(journey) is None


def test_post_requires_csrf(client, ai_calls):
    _to_commitment(client)
    assert client.post("/commitment/generate-milestones").status_code == 400


def test_accept_400_renders_full_commitment_page_with_error(client, ai_calls, monkeypatch):
    from app.services.journey_service import JourneyService, MilestoneCycleError

    journey = _to_commitment(client)
    _post(client, "/commitment/generate-milestones")

    def bad(*a, **k):
        raise MilestoneCycleError("The plan loops back on itself.")

    monkeypatch.setattr(JourneyService, "confirm_milestones", bad)
    resp = _post(client, "/commitment/accept-milestones")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert "<html" in html and 'id="milestone-review"' in html
    assert "The plan loops back on itself." in html
    assert "Commit to this plan" in html
    assert _milestone_count(journey) == 0
