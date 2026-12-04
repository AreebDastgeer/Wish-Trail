import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models import AICallLog, Journey, StagedMilestones, StagedProposal, UserSession


def _fk_targets(table, col):
    return {fk.target_fullname for fk in table.c[col].foreign_keys}


def test_ai_call_log_structure():
    t = AICallLog.__table__
    assert set(t.columns.keys()) == {"id", "session_id", "called_at"}
    assert _fk_targets(t, "session_id") == {"user_session.id"}
    assert not t.c.called_at.nullable and t.c.called_at.server_default is not None
    index_cols = {tuple(c.name for c in i.columns) for i in t.indexes}
    assert ("session_id", "called_at") in index_cols
    assert ("called_at",) in index_cols


def test_staged_milestones_structure():
    t = StagedMilestones.__table__
    assert t.c.journey_id.unique and not t.c.journey_id.nullable
    assert _fk_targets(t, "journey_id") == {"journey.id"}
    assert t.c.revision_count.default.arg == 0
    assert {"milestones_json", "created_at", "updated_at"} <= set(t.columns.keys())


def test_staged_proposal_structure():
    t = StagedProposal.__table__
    assert t.c.consumed.default.arg is False
    assert _fk_targets(t, "journey_id") == {"journey.id"}
    assert _fk_targets(t, "session_id") == {"user_session.id"}
    assert t.c.change_type.type.length == 40
    assert not t.c.journey_id.unique


@pytest.fixture
def ctx(tmp_path):
    if "path" not in db.metadata.tables:
        pytest.skip("Path model (task 3.3) not implemented yet; Journey FK unresolved")
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    app = create_app(cfg)
    with app.app_context():
        tables = [
            m.__table__
            for m in (UserSession, Journey, AICallLog, StagedMilestones, StagedProposal)
        ]
        db.metadata.create_all(db.engine, tables=tables)
        yield
        db.session.rollback()
        db.session.close()
        db.engine.dispose()


def _session_and_journey():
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
    return s, j


def test_defaults_and_unique_staging(ctx):
    s, j = _session_and_journey()
    log = AICallLog(session_id=s.id)
    sm = StagedMilestones(journey_id=j.id, milestones_json="[]")
    sp = StagedProposal(
        journey_id=j.id, session_id=s.id, change_type="REVISE_WISH", change_data="{}"
    )
    db.session.add_all([log, sm, sp])
    db.session.commit()
    assert log.called_at is not None
    assert sm.revision_count == 0
    assert sp.consumed is False

    db.session.add(StagedMilestones(journey_id=j.id, milestones_json="[]"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
