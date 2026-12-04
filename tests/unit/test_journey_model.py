from app.models.journey import Journey, JourneyStatus, WishRevision


def test_status_enum_values():
    assert {s.name for s in JourneyStatus} == {
        "WISH_DISCOVERY", "PATH_DISCOVERY", "COMMITMENT",
        "JOURNEY", "COMPLETED", "ARCHIVED",
    }


def test_journey_columns_and_keys():
    t = Journey.__table__
    assert set(t.columns.keys()) == {
        "id", "session_id", "status", "original_wish", "current_wish",
        "active_path_id", "discovery_turn_count", "discovery_log",
        "wish_plan_divergence", "created_at", "updated_at",
    }
    assert {fk.target_fullname for fk in t.c.session_id.foreign_keys} == {"user_session.id"}
    fk = next(iter(t.c.active_path_id.foreign_keys))
    assert fk.target_fullname == "path.id" and fk.constraint.use_alter
    assert t.c.active_path_id.nullable
    assert t.c.original_wish.nullable and t.c.current_wish.nullable
    assert not t.c.session_id.nullable


def test_journey_defaults():
    t = Journey.__table__
    assert t.c.discovery_turn_count.default.arg == 0
    assert t.c.wish_plan_divergence.default.arg is False
    assert t.c.status.default.arg == JourneyStatus.WISH_DISCOVERY


def test_wish_revision_columns():
    t = WishRevision.__table__
    assert set(t.columns.keys()) == {
        "id", "journey_id", "wish_text", "revision_reason", "created_at",
    }
    assert {fk.target_fullname for fk in t.c.journey_id.foreign_keys} == {"journey.id"}
    assert not t.c.wish_text.nullable and t.c.revision_reason.nullable
