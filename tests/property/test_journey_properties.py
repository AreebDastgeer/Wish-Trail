import itertools
import json
from unittest.mock import patch

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from app import create_app
from app.config import DevelopmentConfig
from app.extensions import db
from app.models.path import Path, PathStatus
from app.services import ai_service
from app.services.journey_service import (
    PATH_CAP,
    JourneyService,
    PathCapReachedError,
)
from app.services.session_service import SessionService
from app.validators import ValidationError

# Each example uses a brand-new session and journey (new UUIDs), so examples
# are isolated without resetting tables. The app is module-scoped, not
# function-scoped, so Hypothesis's function-scoped-fixture check is not hit.
# too_slow is suppressed only because every example does real SQLite commits.
SETTINGS = settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


@pytest.fixture(scope="module")
def app_ctx(tmp_path_factory):
    cfg = DevelopmentConfig()
    cfg.SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path_factory.mktemp('jp') / 't.db'}"
    cfg.AI_CALLS_PER_SESSION_MAX = 10**9
    cfg.AI_CALLS_PER_HOUR_MAX = 10**9
    app = create_app(cfg)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.engine.dispose()


def _new_confirmed_journey(goal="Learn piano"):
    sid = SessionService.create_session("p")[0]
    journey = JourneyService.create_journey(sid)
    JourneyService.confirm_wish(journey.id, sid, {"goal": goal})
    return sid, journey.id


wish_texts = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=80
).filter(lambda s: s.strip())


@SETTINGS
@given(revisions=st.lists(wish_texts, min_size=1, max_size=8))
def test_revise_wish_never_changes_original_wish(app_ctx, revisions):
    """For any sequence of revise_wish operations original_wish never changes.

    **Validates: Requirements 6**
    """
    sid, jid = _new_confirmed_journey()
    original = JourneyService._get_owned(jid, sid).original_wish
    assert original
    for text in revisions:
        try:
            journey = JourneyService.revise_wish(jid, sid, text)
        except ValidationError:
            db.session.rollback()
            continue
        assert journey.original_wish == original
    db.session.expire_all()
    assert JourneyService._get_owned(jid, sid).original_wish == original


# op kinds: 0 generate_paths, 1 variant, 2 own path, 3 reject a pending path
ops = st.lists(
    st.tuples(st.integers(0, 3), st.integers(2, 3), st.integers(0, 5)),
    min_size=1,
    max_size=12,
)


@SETTINGS
@given(operations=ops)
def test_live_path_count_never_exceeds_cap(app_ctx, operations):
    """For any sequence of path add/reject operations PENDING+ACCEPTED <= 6.

    **Validates: Requirements 3**
    """
    sid, jid = _new_confirmed_journey()
    counter = itertools.count()

    def fake_provider(prompt, model, api_key, timeout):
        n = next(counter)
        if fake_provider.kind == "single":
            return json.dumps(
                {"title": f"zeta{n} unique{n}", "description": f"desc {n}"}
            )
        size = fake_provider.size
        return json.dumps(
            {
                "paths": [
                    {
                        "title": f"alpha{n}x{k} beta{n}x{k}",
                        "description": f"desc {n} {k}",
                        "why_distinct": "x",
                    }
                    for k in range(size)
                ]
            }
        )

    def live_paths():
        db.session.expire_all()
        return (
            db.session.execute(
                db.select(Path).where(
                    Path.journey_id == jid,
                    Path.status.in_((PathStatus.PENDING, PathStatus.ACCEPTED)),
                )
            )
            .scalars()
            .all()
        )

    with patch.object(ai_service, "_call_provider", side_effect=fake_provider):
        for kind, size, pick in operations:
            fake_provider.size = size
            fake_provider.kind = "single" if kind in (1, 2) else "batch"
            try:
                if kind == 0:
                    JourneyService.generate_paths(jid, sid)
                elif kind == 1 or kind == 3:
                    pending = [p for p in live_paths() if p.status == PathStatus.PENDING]
                    if pending:
                        target = pending[pick % len(pending)]
                        if kind == 1:
                            JourneyService.request_path_variant(
                                jid, sid, target.id, "make it cheaper"
                            )
                        else:
                            JourneyService.reject_path(jid, sid, target.id, "no")
                    elif kind == 1:
                        JourneyService.propose_own_path(jid, sid, "my own idea")
                else:
                    JourneyService.propose_own_path(jid, sid, "my own idea")
            except (PathCapReachedError, ValidationError):
                db.session.rollback()
            assert len(live_paths()) <= PATH_CAP
