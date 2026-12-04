from datetime import datetime, timedelta

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.journey import Journey, JourneyStatus, WishRevision
from app.models.milestone import Blocker, Milestone, ProgressNote
from app.models.path import Path, PathStatus
from app.services.journey_service import JourneyNotFoundError, JourneyService
from app.services.session_service import SessionService

T0 = datetime(2024, 1, 1, 12, 0, 0)


@pytest.fixture()
def app(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    flask_app = create_app(cfg)
    with flask_app.app_context():
        db.create_all()
        yield flask_app
        db.session.remove()
        db.engine.dispose()


def _journey(sid, offset, wish="w", status=JourneyStatus.COMPLETED):
    j = Journey(
        session_id=sid,
        status=status,
        original_wish=wish,
        created_at=T0 + timedelta(hours=offset),
    )
    db.session.add(j)
    db.session.commit()
    return j


def test_history_isolated_ordered_and_truncated(app):
    a = SessionService.create_session("a")[0]
    b = SessionService.create_session("b")[0]
    j1 = _journey(a, 0, "x" * 300)
    j2 = _journey(a, 1, "short", JourneyStatus.WISH_DISCOVERY)
    jb = _journey(b, 2)

    hist = JourneyService.get_journey_history(a)
    assert [h["id"] for h in hist] == [j2.id, j1.id]
    assert jb.id not in [h["id"] for h in hist]
    assert len(hist[1]["original_wish"]) == 100
    assert hist[0]["original_wish"] == "short"
    assert set(hist[0]) == {"id", "status", "original_wish", "created_at", "updated_at"}
    assert [h["id"] for h in JourneyService.get_journey_history(b)] == [jb.id]
    assert JourneyService.get_journey_history("garbage") == []


def test_detail_enforces_ownership(app):
    a = SessionService.create_session("a")[0]
    b = SessionService.create_session("b")[0]
    j = _journey(a, 0)
    with pytest.raises(JourneyNotFoundError):
        JourneyService.get_journey_detail(j.id, b)
    with pytest.raises(JourneyNotFoundError):
        JourneyService.get_journey_detail("not-a-uuid", a)


def test_detail_full_data_and_chronological_revisions(app):
    a = SessionService.create_session("a")[0]
    j = _journey(a, 0, "orig")
    # Insert out of order; expect chronological retrieval.
    for i in (2, 0, 1):
        db.session.add(
            WishRevision(
                journey_id=j.id, wish_text=f"rev{i}", created_at=T0 + timedelta(minutes=i)
            )
        )
    db.session.add(
        Path(
            journey_id=j.id, title="P", description="d", requirements_text="r",
            challenges_text="c", time_horizon="weeks", status=PathStatus.ACCEPTED,
        )
    )
    m2 = Milestone(journey_id=j.id, title="m2", description="d", rough_duration="1w", order_index=1)
    m1 = Milestone(journey_id=j.id, title="m1", description="d", rough_duration="1w", order_index=0)
    db.session.add_all([m2, m1])
    db.session.commit()
    db.session.add_all(
        [
            ProgressNote(milestone_id=m1.id, note_text="done"),
            Blocker(milestone_id=m1.id, description="stuck"),
        ]
    )
    db.session.commit()

    d = JourneyService.get_journey_detail(j.id, a)
    assert [r["wish_text"] for r in d["wish_revisions"]] == ["rev0", "rev1", "rev2"]
    assert len(d["paths"]) == 1 and d["paths"][0]["status"] == PathStatus.ACCEPTED
    assert [m["title"] for m in d["milestones"]] == ["m1", "m2"]
    assert d["milestones"][0]["progress_notes"][0]["note_text"] == "done"
    assert d["milestones"][0]["blockers"][0]["description"] == "stuck"
    assert d["milestones"][1]["progress_notes"] == []
    assert d["original_wish"] == "orig"
