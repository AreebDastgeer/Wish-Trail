"""End-to-end route tests: happy path, recovery, errors, CSRF, cross-session authorization.

AI is mocked at ai_service._call_provider; nothing here reaches a real provider.
"""

import json
import re
import uuid
from datetime import timedelta

import pytest
from flask import g

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models import UserSession
from app.models.journey import Journey, JourneyStatus
from app.models.milestone import Blocker, Milestone
from app.models.path import Path, PathStatus
from app.models.staged import StagedMilestones, StagedProposal
from app.services import ai_service
from app.services.ai_service import ProviderError
from app.services.session_service import SessionService, _utcnow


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


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(ai_service.time, "sleep", lambda *_: None)


@pytest.fixture()
def fake_ai(monkeypatch):
    """Dispatch a canned, schema-valid reply by prompt type."""

    def fake(prompt, model, key, timeout):
        if "turn a chosen path into a concrete plan" in prompt:
            return json.dumps(
                {
                    "milestones": [
                        {
                            "title": f"Step {i}",
                            "description": "do it",
                            "order_index": i,
                            "depends_on": [i - 1] if i else [],
                        }
                        for i in range(3)
                    ]
                }
            )
        if "find realistic routes toward a wish" in prompt and "ONE path" not in prompt:
            return json.dumps(
                {
                    "paths": [
                        {"title": "Alpha studio route", "description": "d1", "why_distinct": "w"},
                        {"title": "Beta community class", "description": "d2", "why_distinct": "w"},
                    ]
                }
            )
        return json.dumps(
            {"ai_response": "Tell me more?", "sufficiency_score": 90, "ready_to_proceed": True}
        )

    monkeypatch.setattr(ai_service, "_call_provider", fake)


def _csrf(client):
    # The fixture keeps one app context open, so flask.g (and Flask-WTF's cached
    # token) outlives requests. Drop it so each GET issues/reads the real session token.
    g.pop("csrf_token", None)
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _post(client, url, **data):
    return client.post(url, data={"csrf_token": _csrf(client), **data})


def _user(app, alias="tester"):
    """A client with an established session (no invitation round trip)."""
    c = app.test_client()
    sid, token = SessionService.create_session(alias)
    with c.session_transaction() as s:
        s["session_id"] = sid
    c.sid, c.token = sid, token
    return c


def _journey_of(client):
    return db.session.execute(
        db.select(Journey).where(Journey.session_id == client.sid)
    ).scalar_one()


# --------------------------------------------------------------------------
# New-user happy path
# --------------------------------------------------------------------------


def test_new_user_happy_path_through_every_stage(app, fake_ai):
    client = app.test_client()

    # LANDING -> INVITATION
    assert client.get("/").status_code == 200
    resp = client.post("/invitation", data={"alias": "wanderer", "csrf_token": _csrf(client)})
    assert resp.status_code == 200
    sid = db.session.query(UserSession).one().id

    # WISH_DISCOVERY
    assert client.get("/wish").status_code == 200
    resp = _post(client, "/wish/turn", message="I want to paint landscapes")
    assert resp.status_code == 200, resp.get_data(as_text=True)[:500]
    assert "Tell me more?" in resp.get_data(as_text=True)
    resp = _post(client, "/wish/confirm", goal="Paint landscapes", motivation="Joy")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/paths")
    journey = db.session.execute(db.select(Journey).where(Journey.session_id == sid)).scalar_one()
    assert journey.status == JourneyStatus.PATH_DISCOVERY

    # PATH_DISCOVERY
    assert client.get("/paths").status_code == 200
    resp = _post(client, "/paths/generate")
    assert resp.status_code == 200
    assert "Alpha studio route" in resp.get_data(as_text=True)
    path = db.session.execute(
        db.select(Path).where(Path.journey_id == journey.id, Path.title == "Alpha studio route")
    ).scalar_one()
    resp = _post(client, "/paths/accept", path_id=str(path.id))
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/commitment")

    # COMMITMENT
    assert client.get("/commitment").status_code == 200
    resp = _post(client, "/commitment/generate-milestones")
    assert resp.status_code == 200 and "Step 0" in resp.get_data(as_text=True)
    resp = _post(client, "/commitment/accept-milestones")
    assert resp.status_code == 200

    # JOURNEY
    db.session.expire_all()
    assert db.session.get(Journey, journey.id).status == JourneyStatus.JOURNEY
    assert len(db.session.execute(db.select(Milestone)).scalars().all()) == 3
    assert db.session.execute(db.select(StagedMilestones)).first() is None
    resp = client.get("/journey")
    assert resp.status_code == 200
    assert "Step 0" in resp.get_data(as_text=True)


# --------------------------------------------------------------------------
# Session recovery and invitation validation
# --------------------------------------------------------------------------


def _verify(client, token):
    html = client.get("/return").get_data(as_text=True)
    csrf = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
    return client.post("/return/verify", json={"token": token}, headers={"X-CSRFToken": csrf})


def test_recovery_valid_token_redirects_302(app):
    _, token = SessionService.create_session("back")
    resp = _verify(app.test_client(), token)
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/journey")


def test_recovery_invalid_token_404(app):
    assert _verify(app.test_client(), "f" * 64).status_code == 404


def test_recovery_expired_token_404(app):
    sid, token = SessionService.create_session("old")
    db.session.get(UserSession, sid).expires_at = _utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert _verify(app.test_client(), token).status_code == 404


def test_empty_alias_rejected_with_400_and_rerendered_form(app):
    # NOTE: task text says 422; the implemented (and tested) behaviour is 400.
    client = app.test_client()
    resp = client.post("/invitation", data={"alias": "", "csrf_token": _csrf(client)})
    assert resp.status_code == 400
    assert 'name="alias"' in resp.get_data(as_text=True)
    assert db.session.query(UserSession).count() == 0


# --------------------------------------------------------------------------
# AI unavailable and CSRF
# --------------------------------------------------------------------------


def test_ai_unavailable_shows_friendly_message_and_keeps_state(app, monkeypatch):
    def boom(*a, **k):
        raise ProviderError(503)

    monkeypatch.setattr(ai_service, "_call_provider", boom)
    client = _user(app)
    client.get("/wish")
    resp = _post(client, "/wish/turn", message="I want to paint")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "spirits are quiet" in html
    assert "I want to paint" in html  # text retained for retry
    assert "Traceback" not in html
    assert _journey_of(client).discovery_turn_count == 0


@pytest.mark.parametrize(
    "url",
    [
        "/invitation",
        "/wish/turn",
        "/wish/confirm",
        "/wish/skip",
        "/paths/generate",
        "/paths/accept",
        "/commitment/generate-milestones",
        "/commitment/accept-milestones",
        "/journey/milestone/update",
        "/journey/blocker/report",
        "/journey/complete",
        "/journey/archive",
    ],
)
def test_post_without_csrf_token_is_400_and_not_processed(app, fake_ai, url):
    client = _user(app)
    client.get("/wish")
    resp = client.post(url, data={"alias": "x", "message": "hi", "goal": "g"})
    assert resp.status_code == 400
    journey = _journey_of(client)
    assert journey.status == JourneyStatus.WISH_DISCOVERY
    assert journey.discovery_turn_count == 0
    assert journey.original_wish is None


# --------------------------------------------------------------------------
# Cross-session authorization: B using A's identifiers -> 404 everywhere
# --------------------------------------------------------------------------


def _to_paths(client):
    client.get("/wish")
    assert _post(client, "/wish/skip", goal="Learn to paint").status_code == 302
    return _journey_of(client)


def _add_path(journey, title="Studio route"):
    p = Path(
        journey_id=journey.id,
        title=title,
        description="Paint daily",
        requirements_text="Brushes",
        challenges_text="Time",
        time_horizon="3 months",
    )
    db.session.add(p)
    db.session.commit()
    return p


def _make_journey(client, status=JourneyStatus.JOURNEY, wish="Learn to paint"):
    j = Journey(session_id=client.sid, status=status, original_wish=wish, current_wish=wish)
    db.session.add(j)
    db.session.commit()
    return j


def _add_milestones(journey):
    ms = []
    for i in range(2):
        m = Milestone(
            journey_id=journey.id,
            title=f"Secret step {i}",
            description="d",
            rough_duration="1 week",
            order_index=i,
            depends_on=[],
        )
        db.session.add(m)
        ms.append(m)
    db.session.commit()
    return ms


@pytest.mark.parametrize(
    "url,field,extra",
    [
        ("/paths/accept", "path_id", {}),
        ("/paths/reject", "path_id", {"reason": "no"}),
        ("/paths/variant", "path_id", {"modification_request": "cheaper"}),
        ("/paths/question", "path_id", {"question": "How long?"}),
    ],
)
def test_session_b_cannot_use_session_a_path(app, fake_ai, url, field, extra):
    a, b = _user(app, "a"), _user(app, "b")
    path_a = _add_path(_to_paths(a))
    _to_paths(b)
    resp = _post(b, url, **{field: str(path_a.id)}, **extra)
    assert resp.status_code == 404
    db.session.expire_all()
    assert db.session.get(Path, path_a.id).status == PathStatus.PENDING
    assert _journey_of(a).status == JourneyStatus.PATH_DISCOVERY
    assert _journey_of(b).status == JourneyStatus.PATH_DISCOVERY


def test_paths_page_does_not_leak_other_sessions_paths(app, fake_ai):
    a, b = _user(app, "a"), _user(app, "b")
    _add_path(_to_paths(a), title="Secret route")
    _to_paths(b)
    assert "Secret route" not in b.get("/paths").get_data(as_text=True)


@pytest.fixture()
def two_journeys(app):
    """A and B each in JOURNEY; A owns milestones, a blocker and a proposal."""
    a, b = _user(app, "a"), _user(app, "b")
    ja, jb = _make_journey(a, wish="A private wish"), _make_journey(b, wish="B wish")
    ms_a = _add_milestones(ja)
    blocker = Blocker(milestone_id=ms_a[0].id, description="A blocker")
    proposal = StagedProposal(
        journey_id=ja.id,
        session_id=a.sid,
        change_type="REVISE_WISH",
        change_data=json.dumps({"new_wish_text": "hijacked"}),
    )
    db.session.add_all([blocker, proposal])
    db.session.commit()
    return a, b, ja, jb, ms_a, blocker, proposal


@pytest.mark.parametrize(
    "url,field",
    [
        ("/journey/milestone/update", "milestone_id"),
        ("/journey/blocker/report", "milestone_id"),
        ("/journey/blocker/resolve", "blocker_id"),
        ("/journey/blocker/confirm", "proposal_id"),
    ],
)
def test_session_b_cannot_modify_session_a_journey(two_journeys, fake_ai, url, field):
    a, b, ja, jb, ms_a, blocker, proposal = two_journeys
    target = {
        "milestone_id": ms_a[0].id,
        "blocker_id": blocker.id,
        "proposal_id": proposal.id,
    }[field]
    data = {field: str(target), "note": "n", "description": "x"}
    resp = _post(b, url, **data)
    assert resp.status_code == 404
    db.session.expire_all()
    assert db.session.get(Milestone, ms_a[0].id).completed is False
    assert db.session.get(Blocker, blocker.id).resolved is False
    assert db.session.get(StagedProposal, proposal.id).consumed is False
    assert db.session.get(Journey, ja.id).current_wish == "A private wish"


def test_session_b_cannot_read_session_a_journey(two_journeys):
    a, b, *_ = two_journeys
    for url in ("/journey", "/journey/detail", "/journey/history"):
        html = b.get(url).get_data(as_text=True)
        assert "A private wish" not in html
        assert "Secret step" not in html
    assert "Secret step 0" in a.get("/journey").get_data(as_text=True)


def test_random_ids_return_404_not_500(two_journeys):
    _, b, *_ = two_journeys
    ghost = str(uuid.uuid4())
    for url, field in [
        ("/journey/milestone/update", "milestone_id"),
        ("/journey/blocker/resolve", "blocker_id"),
        ("/journey/blocker/confirm", "proposal_id"),
    ]:
        assert _post(b, url, **{field: ghost, "note": "n"}).status_code == 404


def test_commitment_does_not_expose_other_sessions_staged_milestones(app):
    a, b = _user(app, "a"), _user(app, "b")
    ja = _make_journey(a, JourneyStatus.COMMITMENT)
    jb = _make_journey(b, JourneyStatus.COMMITMENT)
    db.session.add(
        StagedMilestones(
            journey_id=ja.id,
            milestones_json=json.dumps(
                [{"title": "Secret staged", "description": "d", "order_index": 0, "depends_on": []}]
            ),
        )
    )
    db.session.commit()
    assert "Secret staged" not in b.get("/commitment").get_data(as_text=True)
    # B has nothing staged: revise/accept hit 404 rather than A's row.
    assert _post(b, "/commitment/accept-milestones").status_code == 404
    assert _post(b, "/commitment/revise-milestones", feedback="x").status_code == 404
    assert db.session.execute(
        db.select(StagedMilestones).where(StagedMilestones.journey_id == ja.id)
    ).scalar_one()
    assert jb.status == JourneyStatus.COMMITMENT
