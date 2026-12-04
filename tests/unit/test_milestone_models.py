import uuid
from datetime import datetime, timedelta

import pytest

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import (
    Blocker,
    Journey,
    Milestone,
    ProgressLog,
    ProgressNote,
    UserSession,
)


def _fk(table, col):
    return {fk.target_fullname for fk in table.c[col].foreign_keys}


def test_milestone_structure():
    t = Milestone.__table__
    assert set(t.columns.keys()) == {
        "id", "journey_id", "title", "description", "rough_duration",
        "order_index", "depends_on", "completed", "completed_at", "created_at",
    }
    assert _fk(t, "journey_id") == {"journey.id"}
    assert t.c.title.type.length == 200
    assert t.c.rough_duration.type.length == 100
    assert t.c.completed_at.nullable
    assert t.c.completed.default.arg is False
    assert t.c.depends_on.default.arg.__name__ == "list" or t.c.depends_on.default is not None


def test_progress_note_structure():
    t = ProgressNote.__table__
    assert set(t.columns.keys()) == {"id", "milestone_id", "note_text", "created_at"}
    assert _fk(t, "milestone_id") == {"milestone.id"}


def test_blocker_structure():
    t = Blocker.__table__
    assert set(t.columns.keys()) == {
        "id", "milestone_id", "description", "resolved", "resolved_at", "created_at",
    }
    assert _fk(t, "milestone_id") == {"milestone.id"}
    assert t.c.resolved.default.arg is False
    assert t.c.resolved_at.nullable


def test_progress_log_structure():
    t = ProgressLog.__table__
    assert set(t.columns.keys()) == {
        "id", "journey_id", "entry_type", "entry_data", "created_at",
    }
    assert _fk(t, "journey_id") == {"journey.id"}
    assert t.c.entry_type.type.length == 40
    assert t.c.entry_data.nullable


@pytest.fixture
def ctx(tmp_path):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'm.db'}"
    app = create_app(cfg)
    with app.app_context():
        db.create_all()
        yield
        db.session.rollback()
        db.session.close()
        db.engine.dispose()


def test_defaults_roundtrip(ctx):
    s = UserSession(
        alias="a",
        token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
        expires_at=datetime.utcnow() + timedelta(days=90),
    )
    db.session.add(s)
    db.session.flush()
    j = Journey(session_id=s.id)
    db.session.add(j)
    db.session.flush()
    m = Milestone(
        journey_id=j.id, title="t", description="d", rough_duration="2 weeks",
        order_index=0,
    )
    db.session.add(m)
    db.session.flush()
    n = ProgressNote(milestone_id=m.id, note_text="done")
    b = Blocker(milestone_id=m.id, description="stuck")
    p = ProgressLog(journey_id=j.id, entry_type="MILESTONE_COMPLETE")
    db.session.add_all([n, b, p])
    db.session.commit()

    assert m.depends_on == []
    assert m.completed is False and m.completed_at is None
    assert m.created_at is not None
    assert b.resolved is False and b.resolved_at is None
    assert n.created_at is not None
    assert p.entry_data is None and p.created_at is not None
