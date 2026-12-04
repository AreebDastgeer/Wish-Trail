"""Task 13.7: QuotaGuard verified end-to-end through the real routes.

The provider (ai_service._call_provider) is mocked; the database is a temp-file
SQLite database; the app is built with low AI_CALLS_* limits on the config.
"""

import json
import re
from datetime import timedelta

import pytest
from flask import g

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models import AICallLog
from app.models.journey import Journey, JourneyStatus
from app.models.milestone import Milestone
from app.models.path import Path
from app.models.staged import StagedMilestones, StagedProposal
from app.services import ai_service
from app.services.ai_quota import QUOTA_MESSAGE, QuotaGuard, _utcnow
from app.services.ai_service import ProviderError
from app.services.session_service import SessionService

SESSION_MAX = 3
HOUR_MAX = 100


def _make_app(tmp_path, session_max, hour_max):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'q.db'}"
    cfg.AI_CALLS_PER_SESSION_MAX = session_max
    cfg.AI_CALLS_PER_HOUR_MAX = hour_max
    flask_app = create_app(cfg)
    limiter.reset()
    return flask_app


@pytest.fixture()
def make_client(tmp_path):
    """Factory: build an app with the given limits; returns a client factory."""
    contexts = []

    def build(session_max=SESSION_MAX, hour_max=HOUR_MAX):
        flask_app = _make_app(tmp_path, session_max, hour_max)
        ctx = flask_app.app_context()
        ctx.push()
        contexts.append(ctx)
        db.create_all()

        def new_client():
            c = flask_app.test_client()
            sid, _ = SessionService.create_session("tester")
            with c.session_transaction() as s:
                s["session_id"] = sid
            c.sid = sid
            return c

        return flask_app, new_client

    yield build
    db.session.remove()
    db.engine.dispose()
    for ctx in reversed(contexts):
        ctx.pop()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(ai_service.time, "sleep", lambda *_: None)


class Provider:
    """Mock provider that records every request and answers by prompt kind."""

    def __init__(self):
        self.calls = []
        self.behaviour = None  # callable(n) -> text, or raises

    def __call__(self, prompt, model, key, timeout):
        self.calls.append(prompt)
        return self.behaviour(len(self.calls))


@pytest.fixture()
def provider(monkeypatch):
    p = Provider()
    monkeypatch.setattr(ai_service, "_call_provider", p)
    return p


def _wish_reply(_n=0):
    return json.dumps(
        {"ai_response": "Tell me more?", "sufficiency_score": 40, "ready_to_proceed": False}
    )


def _csrf(client):
    # The test keeps one app context open, so Flask-WTF's cached g.csrf_token
    # would leak between clients; drop it so each client gets its own token.
    g.pop("csrf_token", None)
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _post(client, url, **data):
    return client.post(url, data={"csrf_token": _csrf(client), **data})


def _turn(client, msg="I want to paint"):
    return _post(client, "/wish/turn", message=msg)


def _reset_discovery_budget(client):
    """Let a rate-limit test send many wish turns despite the 3-turn budget."""
    db.session.expire_all()
    journey = db.session.execute(
        db.select(Journey).where(Journey.session_id == client.sid)
    ).scalar_one()
    journey.discovery_turn_count = 0
    db.session.commit()


def _rows(session_id=None):
    db.session.expire_all()
    q = db.select(AICallLog)
    if session_id is not None:
        q = q.where(AICallLog.session_id == session_id)
    return db.session.execute(q).scalars().all()


def _assert_quota_page(resp):
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert resp.status_code != 429
    assert resp.mimetype == "text/html"
    assert QUOTA_MESSAGE in html
    assert not html.lstrip().startswith("{")
    assert "Traceback" not in html
    return html


# ---------------------------------------------------------------- caps


def test_session_cap_blocks_fourth_wish_turn(make_client, provider):
    # Cap of 2 keeps the blocked turn inside the 3-turn discovery budget.
    _, new_client = make_client(session_max=2)
    provider.behaviour = _wish_reply
    c = new_client()
    c.get("/wish")
    for _ in range(2):
        resp = _turn(c)
        assert resp.status_code == 200
        assert "Tell me more?" in resp.get_data(as_text=True)
    assert len(provider.calls) == 2

    resp = _turn(c, "my precious words")
    html = _assert_quota_page(resp)
    assert "my precious words" in html  # text is kept for the user
    assert "<html" not in html  # fragment, not an error page
    assert len(provider.calls) == 2  # provider not hit
    assert len(_rows(c.sid)) == 2  # blocked call is not recorded


def test_session_cap_is_per_session(make_client, provider):
    _, new_client = make_client(session_max=1)
    provider.behaviour = _wish_reply
    a, b = new_client(), new_client()
    a.get("/wish")
    b.get("/wish")
    assert "Tell me more?" in _turn(a).get_data(as_text=True)
    _assert_quota_page(_turn(a))
    assert "Tell me more?" in _turn(b).get_data(as_text=True)  # other session unaffected
    assert len(provider.calls) == 2


def test_hourly_cap_blocks_third_session(make_client, provider):
    _, new_client = make_client(session_max=50, hour_max=2)
    provider.behaviour = _wish_reply
    clients = [new_client() for _ in range(3)]
    for c in clients:
        c.get("/wish")
    for c in clients[:2]:
        assert "Tell me more?" in _turn(c).get_data(as_text=True)
    resp = _turn(clients[2], "third words")
    html = _assert_quota_page(resp)
    assert "third words" in html
    assert len(provider.calls) == 2
    assert len(_rows(clients[2].sid)) == 0


def test_hourly_window_expires_after_an_hour(make_client, provider):
    _, new_client = make_client(session_max=50, hour_max=2)
    provider.behaviour = _wish_reply
    c = new_client()
    c.get("/wish")
    _turn(c)
    _turn(c)
    _assert_quota_page(_turn(c))
    for row in _rows():
        row.called_at = _utcnow() - timedelta(hours=2)
    db.session.commit()
    assert "Tell me more?" in _turn(c).get_data(as_text=True)
    assert len(provider.calls) == 3


def test_quota_response_is_not_the_rate_limit_response(make_client, provider):
    """Flask-Limiter 429 (endpoint) and QuotaGuard (AI budget) are distinct."""
    _, new_client = make_client(session_max=50, hour_max=100)
    provider.behaviour = _wish_reply
    c = new_client()
    c.get("/wish")
    token = _csrf(c)
    for _ in range(10):
        r = c.post("/wish/turn", data={"message": "hi", "csrf_token": token})
        assert r.status_code == 200
        _reset_discovery_budget(c)  # keep each request within the 3-turn budget
    limited = c.post("/wish/turn", data={"message": "hi", "csrf_token": token})
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert QUOTA_MESSAGE not in limited.get_data(as_text=True)
    assert len(provider.calls) == 10  # limiter rejection never reached the provider
    assert len(_rows(c.sid)) == 10


def test_quota_exhausted_has_no_retry_after_and_is_200(make_client, provider):
    _, new_client = make_client(session_max=1)
    provider.behaviour = _wish_reply
    c = new_client()
    c.get("/wish")
    _turn(c)
    resp = _turn(c)
    _assert_quota_page(resp)
    assert "Retry-After" not in resp.headers
    assert "wait about" not in resp.get_data(as_text=True)


def test_limiter_429_does_not_consume_quota(make_client, provider):
    _, new_client = make_client(session_max=50, hour_max=100)
    provider.behaviour = _wish_reply
    c = new_client()
    c.get("/wish")
    token = _csrf(c)
    for _ in range(12):
        c.post("/wish/turn", data={"message": "hi", "csrf_token": token})
        _reset_discovery_budget(c)
    assert len(_rows(c.sid)) == 10


# ---------------------------------------------------- retries and failures


def test_failed_action_records_all_three_attempts(make_client, provider):
    _, new_client = make_client(session_max=10)

    def boom(_n):
        raise ProviderError(503)

    provider.behaviour = boom
    c = new_client()
    c.get("/wish")
    resp = _turn(c)
    assert resp.status_code == 200
    assert "spirits are quiet" in resp.get_data(as_text=True)
    assert len(provider.calls) == 3
    assert len(_rows(c.sid)) == 3  # 1 initial + 2 retries


def test_retry_then_success_counts_every_attempt(make_client, provider):
    _, new_client = make_client(session_max=10)

    def flaky(n):
        if n < 3:
            raise ProviderError(429, retry_after=0)
        return _wish_reply()

    provider.behaviour = flaky
    c = new_client()
    c.get("/wish")
    resp = _turn(c)
    assert "Tell me more?" in resp.get_data(as_text=True)
    assert len(provider.calls) == 3
    assert len(_rows(c.sid)) == 3


def test_invalid_json_is_retried_and_counted(make_client, provider):
    _, new_client = make_client(session_max=10)
    provider.behaviour = lambda n: "not json" if n == 1 else _wish_reply()
    c = new_client()
    c.get("/wish")
    assert "Tell me more?" in _turn(c).get_data(as_text=True)
    assert len(provider.calls) == 2
    assert len(_rows(c.sid)) == 2


def test_non_retryable_error_counts_single_attempt(make_client, provider):
    _, new_client = make_client(session_max=10)

    def forbidden(_n):
        raise ProviderError(403)

    provider.behaviour = forbidden
    c = new_client()
    c.get("/wish")
    assert "spirits are quiet" in _turn(c).get_data(as_text=True)
    assert len(provider.calls) == 1
    assert len(_rows(c.sid)) == 1


def test_retries_count_toward_session_quota(make_client, provider):
    """One failed action (3 attempts) uses the whole budget of 3."""
    _, new_client = make_client(session_max=3)

    def boom(_n):
        raise ProviderError(503)

    provider.behaviour = boom
    c = new_client()
    c.get("/wish")
    assert "spirits are quiet" in _turn(c).get_data(as_text=True)
    assert len(provider.calls) == 3
    _assert_quota_page(_turn(c))
    assert len(provider.calls) == 3  # next action never reaches the provider


def test_retries_are_not_blocked_mid_action(make_client, provider):
    """The quota is checked once per action; retries may exceed the cap."""
    _, new_client = make_client(session_max=1)

    def boom(_n):
        raise ProviderError(503)

    provider.behaviour = boom
    c = new_client()
    c.get("/wish")
    resp = _turn(c)
    assert "spirits are quiet" in resp.get_data(as_text=True)
    assert QUOTA_MESSAGE not in resp.get_data(as_text=True)
    assert len(provider.calls) == 3
    assert len(_rows(c.sid)) == 3
    _assert_quota_page(_turn(c))


def test_hourly_cap_counts_retry_attempts(make_client, provider):
    _, new_client = make_client(session_max=50, hour_max=3)

    def boom(_n):
        raise ProviderError(503)

    provider.behaviour = boom
    a, b = new_client(), new_client()
    a.get("/wish")
    b.get("/wish")
    _turn(a)  # 3 attempts recorded
    _assert_quota_page(_turn(b))
    assert len(provider.calls) == 3


def test_record_attempt_ignores_limits_but_check_enforces_them(make_client):
    app, new_client = make_client(session_max=1)
    c = new_client()
    QuotaGuard.record_attempt(c.sid)
    QuotaGuard.record_attempt(c.sid)
    assert len(_rows(c.sid)) == 2
    from app.services.ai_quota import QuotaExhaustedError

    with pytest.raises(QuotaExhaustedError):
        QuotaGuard.check_and_record(c.sid)
    assert len(_rows(c.sid)) == 2


# ------------------------------------------------- every AI-calling route


def _seed_cap(client, session_max):
    for _ in range(session_max):
        QuotaGuard.record_attempt(client.sid)


def _journey(client):
    return db.session.execute(
        db.select(Journey).where(Journey.session_id == client.sid)
    ).scalar_one()


def _setup_wish(client):
    client.get("/wish")
    return "/wish/turn", {"message": "kept text"}, "kept text"


def _setup_paths(client):
    client.get("/wish")
    assert _post(client, "/wish/skip", goal="Learn to paint").status_code == 302
    journey = _journey(client)
    db.session.add(
        Path(
            journey_id=journey.id,
            title="Studio route",
            description="Paint daily",
            requirements_text="Brushes",
            challenges_text="Time",
            time_horizon="3 months",
        )
    )
    db.session.commit()
    return journey


def _setup_generate(client):
    _setup_paths(client)
    return "/paths/generate", {}, None


def _setup_variant(client):
    journey = _setup_paths(client)
    path = db.session.execute(db.select(Path).where(Path.journey_id == journey.id)).scalars().first()
    return "/paths/variant", {"path_id": str(path.id), "modification_request": "cheaper"}, None


def _setup_question(client):
    journey = _setup_paths(client)
    path = db.session.execute(db.select(Path).where(Path.journey_id == journey.id)).scalars().first()
    return "/paths/question", {"path_id": str(path.id), "question": "How long?"}, None


def _setup_milestones(client):
    journey = _setup_paths(client)
    path = db.session.execute(db.select(Path).where(Path.journey_id == journey.id)).scalars().first()
    assert _post(client, "/paths/accept", path_id=str(path.id)).status_code == 302
    return "/commitment/generate-milestones", {}, None


def _setup_blocker(client):
    j = Journey(
        session_id=client.sid,
        status=JourneyStatus.JOURNEY,
        original_wish="Learn to paint landscapes",
        current_wish="Learn to paint landscapes",
    )
    db.session.add(j)
    db.session.commit()
    m = Milestone(
        journey_id=j.id,
        title="Step 0",
        description="d",
        rough_duration="1 week",
        order_index=0,
        depends_on=[],
    )
    db.session.add(m)
    db.session.commit()
    return "/journey/blocker/report", {"milestone_id": str(m.id), "description": "No time"}, None


ROUTES = [
    ("wish_turn", _setup_wish),
    ("paths_generate", _setup_generate),
    ("paths_variant", _setup_variant),
    ("paths_question", _setup_question),
    ("generate_milestones", _setup_milestones),
    ("blocker_report", _setup_blocker),
]


@pytest.mark.parametrize("setup", [r[1] for r in ROUTES], ids=[r[0] for r in ROUTES])
def test_every_ai_route_returns_quota_message_without_provider(make_client, provider, setup):
    _, new_client = make_client(session_max=3)
    provider.behaviour = lambda n: pytest.fail("provider must not be called")
    c = new_client()
    url, data, kept = setup(c)
    _seed_cap(c, 3)
    before = len(_rows(c.sid))

    resp = _post(c, url, **data)
    html = _assert_quota_page(resp)
    if kept:
        assert kept in html
    assert provider.calls == []
    assert len(_rows(c.sid)) == before


@pytest.mark.parametrize("setup", [r[1] for r in ROUTES], ids=[r[0] for r in ROUTES])
def test_every_ai_route_blocked_by_hourly_cap_from_other_sessions(make_client, provider, setup):
    _, new_client = make_client(session_max=50, hour_max=2)
    provider.behaviour = lambda n: pytest.fail("provider must not be called")
    other = new_client()
    _seed_cap(other, 2)
    c = new_client()
    url, data, _ = setup(c)

    html = _assert_quota_page(_post(c, url, **data))
    assert html
    assert provider.calls == []
    assert len(_rows(c.sid)) == 0


def test_blocked_blocker_and_milestone_actions_write_nothing(make_client, provider):
    _, new_client = make_client(session_max=1)
    provider.behaviour = lambda n: pytest.fail("provider must not be called")
    c = new_client()
    url, data, _ = _setup_blocker(c)
    _seed_cap(c, 1)
    _assert_quota_page(_post(c, url, **data))
    assert db.session.execute(db.select(StagedProposal)).first() is None

    d = new_client()
    url, data, _ = _setup_milestones(d)
    _seed_cap(d, 1)
    _assert_quota_page(_post(d, url, **data))
    assert db.session.execute(db.select(StagedMilestones)).first() is None


def test_successful_ai_routes_each_record_one_attempt(make_client, provider):
    _, new_client = make_client(session_max=10)

    def reply(_n):
        return json.dumps(
            {
                "milestones": [
                    {"title": f"S{i}", "description": "d", "order_index": i,
                     "depends_on": [i - 1] if i else []}
                    for i in range(3)
                ]
            }
        )

    provider.behaviour = reply
    c = new_client()
    url, data, _ = _setup_milestones(c)
    resp = _post(c, url, **data)
    assert resp.status_code == 200
    assert QUOTA_MESSAGE not in resp.get_data(as_text=True)
    assert len(provider.calls) == 1
    assert len(_rows(c.sid)) == 1
