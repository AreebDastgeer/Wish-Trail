import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.milestone import (
    Blocker,
    Milestone,
    ProgressLog,
    ProgressLogType,
    ProgressNote,
)
from app.services import ai_service
from app.services.journey_service import JourneyNotFoundError, JourneyService
from app.services.session_service import SessionService
from app.validators import ValidationError


def _ms(n):
    return [
        {"title": f"Step {i}", "description": f"d{i}", "order_index": i, "depends_on": []}
        for i in range(n)
    ]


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
        JourneyService.confirm_wish(journey.id, sid, {"goal": "Learn piano"})
        reply = json.dumps(
            {
                "paths": [
                    {"title": "Study formally", "description": "d", "why_distinct": "x"},
                    {"title": "Build alone", "description": "d", "why_distinct": "x"},
                ]
            }
        )
        with patch.object(ai_service, "_call_provider", return_value=reply):
            paths = JourneyService.generate_paths(journey.id, sid)
        JourneyService.accept_path(journey.id, sid, paths[0].id)
        JourneyService.confirm_milestones(journey.id, sid, _ms(3))
        mids = [
            m.id
            for m in db.session.execute(
                db.select(Milestone).order_by(Milestone.order_index)
            ).scalars()
        ]
        yield sid, journey.id, mids
        db.session.remove()
        db.engine.dispose()


def _all(model):
    return db.session.execute(db.select(model)).scalars().all()


@pytest.mark.parametrize("note", [None, "", "   "])
def test_completing_without_note_raises(ctx, note):
    sid, jid, mids = ctx
    with pytest.raises(ValidationError):
        JourneyService.update_milestone_status(jid, sid, mids[0], "completed", note)
    assert not db.session.get(Milestone, mids[0]).completed
    assert _all(ProgressNote) == []
    assert _all(ProgressLog) == []


def test_completing_records_note_and_log(ctx):
    sid, jid, mids = ctx
    m = JourneyService.update_milestone_status(jid, sid, mids[0], "completed", "Done!")
    assert m.completed and m.completed_at is not None
    notes = _all(ProgressNote)
    assert [(n.milestone_id, n.note_text) for n in notes] == [(mids[0], "Done!")]
    logs = _all(ProgressLog)
    assert len(logs) == 1
    assert logs[0].journey_id == jid
    assert logs[0].entry_type == ProgressLogType.MILESTONE_COMPLETE.value
    assert json.loads(logs[0].entry_data) == {"milestone_id": str(mids[0])}


def test_already_completed_and_unknown_milestone(ctx):
    sid, jid, mids = ctx
    JourneyService.update_milestone_status(jid, sid, mids[0], "completed", "x")
    with pytest.raises(ValidationError):
        JourneyService.update_milestone_status(jid, sid, mids[0], "completed", "y")
    with pytest.raises(JourneyNotFoundError):
        JourneyService.update_milestone_status(
            jid, sid, "00000000-0000-0000-0000-000000000000", "completed", "y"
        )
    assert len(_all(ProgressNote)) == 1


def test_other_session_cannot_update(ctx):
    sid, jid, mids = ctx
    other = SessionService.create_session("b")[0]
    with pytest.raises(JourneyNotFoundError):
        JourneyService.update_milestone_status(jid, other, mids[0], "completed", "x")


def test_reentry_without_active_journey(ctx):
    other = SessionService.create_session("b")[0]
    assert JourneyService.get_contextual_reentry(other) == {"active_journey": None}


def test_reentry_with_no_progress(ctx):
    sid, jid, mids = ctx
    r = JourneyService.get_contextual_reentry(sid)
    assert r["active_journey"].id == jid
    assert r["last_completed_milestone"] is None
    assert r["latest_progress_log_entry"] is None
    assert r["unresolved_blocker"] is None


def test_reentry_returns_most_recent_events(ctx):
    sid, jid, mids = ctx
    JourneyService.update_milestone_status(jid, sid, mids[0], "completed", "one")
    JourneyService.update_milestone_status(jid, sid, mids[1], "completed", "two")
    base = datetime(2030, 1, 1)
    db.session.get(Milestone, mids[0]).completed_at = base
    db.session.get(Milestone, mids[1]).completed_at = base + timedelta(days=1)
    for i, log in enumerate(_all(ProgressLog)):
        log.created_at = base + timedelta(days=i)
    newest = ProgressLog(
        journey_id=jid,
        entry_type=ProgressLogType.BLOCKER_REPORTED.value,
        created_at=base + timedelta(days=10),
    )
    db.session.add(newest)
    db.session.add_all(
        [
            Blocker(
                milestone_id=mids[2],
                description="newer",
                created_at=base + timedelta(days=5),
            ),
            Blocker(
                milestone_id=mids[2],
                description="oldest",
                created_at=base + timedelta(days=2),
            ),
            Blocker(
                milestone_id=mids[2],
                description="resolved",
                resolved=True,
                created_at=base,
            ),
        ]
    )
    db.session.commit()
    r = JourneyService.get_contextual_reentry(sid)
    assert r["last_completed_milestone"].id == mids[1]
    assert r["latest_progress_log_entry"].id == newest.id
    assert r["unresolved_blocker"].description == "oldest"
