import json
import re

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db, limiter
from app.models.journey import Journey, JourneyStatus
from app.models.milestone import Blocker, Milestone, ProgressLog
from app.models.staged import StagedProposal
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
def coaching_ai(monkeypatch):
    def fake(prompt, model, key, timeout):
        return json.dumps(
            {
                "response_text": "Try a smaller step.",
                "proposed_changes": [
                    {
                        "type": "ADD_MILESTONE",
                        "data": {"title": "Warm-up step", "description": "tiny"},
                    },
                    {
                        "type": "REVISE_WISH",
                        "data": {"new_wish_text": "Paint a little"},
                    },
                ],
            }
        )

    monkeypatch.setattr(ai_service, "_call_provider", fake)


def _csrf(client):
    html = client.get("/").get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _post(client, url, **data):
    return client.post(url, data={"csrf_token": _csrf(client), **data})


def _make_journey(client, status=JourneyStatus.JOURNEY):
    j = Journey(
        session_id=client.sid,
        status=status,
        original_wish="Learn to paint landscapes",
        current_wish="Learn to paint landscapes",
    )
    db.session.add(j)
    db.session.commit()
    ms = []
    for i in range(2):
        m = Milestone(
            journey_id=j.id,
            title=f"Step {i}",
            description="d",
            rough_duration="1 week",
            order_index=i,
            depends_on=[],
        )
        db.session.add(m)
        ms.append(m)
    db.session.commit()
    return j, ms


def _log_types(journey):
    db.session.expire_all()
    return [
        e.entry_type
        for e in db.session.execute(
            db.select(ProgressLog).where(ProgressLog.journey_id == journey.id)
        ).scalars()
    ]


def test_journey_without_active_redirects_to_history(client):
    resp = client.get("/journey")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/journey/history")


def test_journey_requires_session(app):
    assert app.test_client().get("/journey").headers["Location"].endswith("/")


def test_history_offers_new_journey_only_without_active(client):
    html = client.get("/journey/history").get_data(as_text=True)
    assert "Start a new journey" in html
    _make_journey(client)
    html = client.get("/journey/history").get_data(as_text=True)
    assert "Start a new journey" not in html
    assert "Learn to paint landscapes" in html


def test_journey_shows_completed_milestone(client):
    j, ms = _make_journey(client)
    resp = _post(client, "/journey/milestone/update", milestone_id=str(ms[0].id), note="Done it")
    assert resp.status_code == 302
    html = client.get("/journey").get_data(as_text=True)
    assert "Last completed: Step 0" in html
    assert "MILESTONE_COMPLETE" in _log_types(j)


def test_milestone_update_without_note_is_400(client):
    j, ms = _make_journey(client)
    resp = _post(client, "/journey/milestone/update", milestone_id=str(ms[0].id), note=" ")
    assert resp.status_code == 400


def test_journey_redirects_to_stage_page_before_journey(client):
    _make_journey(client, JourneyStatus.PATH_DISCOVERY)
    assert client.get("/journey").headers["Location"].endswith("/paths")


def test_blocker_report_stages_proposals_only(client, coaching_ai):
    j, ms = _make_journey(client)
    resp = _post(client, "/journey/blocker/report", milestone_id=str(ms[0].id), description="No time")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Try a smaller step." in html
    proposals = db.session.execute(db.select(StagedProposal)).scalars().all()
    assert len(proposals) == 2
    for p in proposals:
        assert str(p.id) in html
    assert "ADD_MILESTONE" not in html and "change_data" not in html
    assert "Warm-up step" not in html
    assert len(db.session.execute(db.select(Milestone)).scalars().all()) == 2


def test_blocker_confirm_applies_once_then_409(client, coaching_ai):
    j, ms = _make_journey(client)
    _post(client, "/journey/blocker/report", milestone_id=str(ms[0].id), description="No time")
    db.session.expire_all()
    add = db.session.execute(
        db.select(StagedProposal).where(StagedProposal.change_type == "ADD_MILESTONE")
    ).scalar_one()
    resp = _post(client, "/journey/blocker/confirm", proposal_id=str(add.id))
    assert resp.status_code == 200
    db.session.expire_all()
    assert db.session.get(StagedProposal, add.id).consumed is True
    titles = [m.title for m in db.session.execute(db.select(Milestone)).scalars()]
    assert "Warm-up step" in titles
    again = _post(client, "/journey/blocker/confirm", proposal_id=str(add.id))
    assert again.status_code == 409


def test_blocker_confirm_unknown_proposal_is_404(client):
    _make_journey(client)
    resp = _post(client, "/journey/blocker/confirm", proposal_id="not-a-uuid")
    assert resp.status_code == 404


def test_blocker_report_ai_unavailable_shows_holding(client, monkeypatch):
    def boom(*a, **k):
        raise ProviderError(503)

    monkeypatch.setattr(ai_service, "_call_provider", boom)
    j, ms = _make_journey(client)
    resp = _post(client, "/journey/blocker/report", milestone_id=str(ms[0].id), description="Stuck")
    assert resp.status_code == 200
    assert "spirits are quiet" in resp.get_data(as_text=True)
    assert db.session.execute(db.select(StagedProposal)).first() is None


def test_resolve_blocker(client):
    j, ms = _make_journey(client)
    b = Blocker(milestone_id=ms[0].id, description="stuck")
    db.session.add(b)
    db.session.commit()
    assert _post(client, "/journey/blocker/resolve", blocker_id=str(b.id)).status_code == 302
    db.session.expire_all()
    assert db.session.get(Blocker, b.id).resolved is True
    assert "BLOCKER_RESOLVED" in _log_types(j)


def test_wish_revise_shows_divergence_warning(client):
    j, _ = _make_journey(client)
    resp = _post(client, "/journey/wish/revise", new_wish_text="Run a marathon quickly")
    assert resp.status_code == 200
    assert "drifted far" in resp.get_data(as_text=True)
    assert "WISH_REVISED" in _log_types(j)


def test_wish_revise_empty_is_400(client):
    _make_journey(client)
    assert _post(client, "/journey/wish/revise", new_wish_text="").status_code == 400


def test_detail_page(client):
    _make_journey(client)
    html = client.get("/journey/detail").get_data(as_text=True)
    assert "Step 0" in html and "Wish history" in html


@pytest.mark.parametrize(
    "url,status,entry",
    [
        ("/journey/complete", JourneyStatus.COMPLETED, "JOURNEY_COMPLETED"),
        ("/journey/archive", JourneyStatus.ARCHIVED, "JOURNEY_ARCHIVED"),
    ],
)
def test_complete_and_archive(client, url, status, entry):
    j, _ = _make_journey(client)
    resp = _post(client, url)
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/journey/history")
    db.session.expire_all()
    assert db.session.get(Journey, j.id).status == status
    assert _log_types(j).count(entry) == 1


def test_post_requires_csrf(client):
    _make_journey(client)
    assert client.post("/journey/complete").status_code == 400
