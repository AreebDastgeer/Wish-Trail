import json
from unittest.mock import patch

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.path import Path, PathStatus
from app.services import ai_service
from app.services.ai_service import AIUnavailableError, ProviderError
from app.services.journey_service import (
    JourneyNotFoundError,
    JourneyService,
    PathCapReachedError,
)
from app.services.session_service import SessionService


def _reply(*titles):
    return json.dumps(
        {
            "paths": [
                {"title": t, "description": f"About {t}", "why_distinct": "Different"}
                for t in titles
            ]
        }
    )


GOOD = _reply("Study formally at university", "Build projects on your own")


@pytest.fixture()
def ctx(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    cfg.AI_CALLS_PER_SESSION_MAX = 100
    cfg.AI_CALLS_PER_HOUR_MAX = 100
    app = create_app(cfg)
    with app.app_context():
        db.create_all()
        sid = SessionService.create_session("a")[0]
        journey = JourneyService.create_journey(sid)
        JourneyService.confirm_wish(
            journey.id, sid, {"goal": "Learn piano", "motivation": "Joy"}
        )
        yield sid, journey.id
        db.session.remove()
        db.engine.dispose()


def _paths(jid):
    return db.session.execute(db.select(Path).where(Path.journey_id == jid)).scalars().all()


def test_generates_pending_paths(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", return_value=GOOD) as p:
        out = JourneyService.generate_paths(jid, sid)
    assert [x.status for x in out] == [PathStatus.PENDING] * 2
    assert len(_paths(jid)) == 2
    assert {x.generation_batch for x in out} == {1}
    prompt = p.call_args[0][0]
    assert "Learn piano" in prompt and "Joy" in prompt


def test_cap_enforced_at_six(ctx):
    sid, jid = ctx
    batches = [
        _reply("Alpha route one", "Beta way two", "Gamma trail three"),
        _reply("Delta street four", "Epsilon lane five", "Zeta road six"),
    ]
    with patch.object(ai_service, "_call_provider", side_effect=batches):
        JourneyService.generate_paths(jid, sid)
        JourneyService.generate_paths(jid, sid)
    assert len(_paths(jid)) == 6
    with patch.object(ai_service, "_call_provider") as p:
        with pytest.raises(PathCapReachedError):
            JourneyService.generate_paths(jid, sid)
    p.assert_not_called()


def test_similar_item_dropped_distinct_kept(ctx):
    sid, jid = ctx
    mixed = _reply(
        "Learn piano with a good teacher",
        "Learn piano with a good tutor",
        "Busk in the street daily",
    )
    with patch.object(ai_service, "_call_provider", return_value=mixed):
        out = JourneyService.generate_paths(jid, sid)
    assert [p.title for p in out] == [
        "Learn piano with a good teacher",
        "Busk in the street daily",
    ]
    assert len(_paths(jid)) == 2


def test_all_similar_to_live_paths_returns_empty(ctx):
    sid, jid = ctx
    first = _reply("Learn piano with a good teacher", "Busk in the street daily")
    again = _reply("Learn piano with a good tutor", "Busk in the street daily today")
    with patch.object(ai_service, "_call_provider", side_effect=[first, again]):
        JourneyService.generate_paths(jid, sid)
        assert JourneyService.generate_paths(jid, sid) == []
    assert len(_paths(jid)) == 2


def test_tolerant_parsing_trims_and_truncates(ctx):
    sid, jid = ctx
    long_title = " ".join(f"w{i}" for i in range(12))
    raw = json.dumps({"paths": [
        {"title": f"{long_title} {n}x", "description": "d"} for n in range(5)
    ]})
    with patch.object(ai_service, "_call_provider", return_value=raw):
        out = JourneyService.generate_paths(jid, sid)
    assert all(len(p.title.split()) == 8 for p in out)


def test_only_pending_or_accepted_count_toward_cap(ctx):
    sid, jid = ctx
    batches = [
        _reply("Alpha route one", "Beta way two", "Gamma trail three"),
        _reply("Delta street four", "Epsilon lane five", "Zeta road six"),
        _reply("Eta avenue seven", "Theta drive eight"),
    ]
    with patch.object(ai_service, "_call_provider", side_effect=batches):
        JourneyService.generate_paths(jid, sid)
        JourneyService.generate_paths(jid, sid)
        for p in _paths(jid)[:2]:
            p.status = PathStatus.REJECTED
        db.session.commit()
        out = JourneyService.generate_paths(jid, sid)
    assert len(out) == 2
    assert len([p for p in _paths(jid) if p.status != PathStatus.REJECTED]) == 6


def test_ai_unavailable_writes_nothing(ctx):
    sid, jid = ctx
    with patch.object(ai_service, "_call_provider", side_effect=ProviderError(503)), \
            patch.object(ai_service.time, "sleep"):
        with pytest.raises(AIUnavailableError):
            JourneyService.generate_paths(jid, sid)
    assert _paths(jid) == []


def test_other_session_gets_not_found(ctx):
    _, jid = ctx
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.generate_paths(jid, other)
