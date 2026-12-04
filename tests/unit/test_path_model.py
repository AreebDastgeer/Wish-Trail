from app.models.path import Path, PathStatus


def test_status_enum_values():
    assert {s.name for s in PathStatus} == {"PENDING", "ACCEPTED", "REJECTED"}


def test_path_columns_and_keys():
    t = Path.__table__
    assert t.name == "path"
    assert set(t.columns.keys()) == {
        "id", "journey_id", "title", "description", "requirements_text",
        "challenges_text", "time_horizon", "status", "generation_batch",
        "rejection_reason", "created_at",
    }
    assert {fk.target_fullname for fk in t.c.journey_id.foreign_keys} == {"journey.id"}
    assert t.c.title.type.length == 200
    assert t.c.time_horizon.type.length == 20
    assert t.c.rejection_reason.nullable
    assert not t.c.journey_id.nullable and not t.c.title.nullable


def test_path_defaults():
    t = Path.__table__
    assert t.c.generation_batch.default.arg == 0
    assert t.c.status.default.arg == PathStatus.PENDING
