import pytest

from app.ai_schemas import (
    AIResponseInvalidError,
    validate_journey_coaching,
    validate_milestone_generation,
    validate_path_generation,
    validate_wish_discovery_turn,
)


def _path(i=0):
    return {"title": f"Path {i}", "description": "d", "why_distinct": "w"}


def _ms(i=0):
    return {"title": f"M{i}", "description": "d", "order_index": i, "depends_on": []}


def test_error_is_value_error():
    assert issubclass(AIResponseInvalidError, ValueError)


def test_wish_discovery_valid_and_invalid():
    good = {"ai_response": "hi", "sufficiency_score": 70, "ready_to_proceed": False}
    assert validate_wish_discovery_turn(good) == good
    for key in good:
        bad = {k: v for k, v in good.items() if k != key}
        with pytest.raises(AIResponseInvalidError):
            validate_wish_discovery_turn(bad)
    for score in (101, -1, True, "5"):
        with pytest.raises(AIResponseInvalidError):
            validate_wish_discovery_turn({**good, "sufficiency_score": score})
    with pytest.raises(AIResponseInvalidError):
        validate_wish_discovery_turn([])


def test_path_generation_counts():
    for n in (2, 3):
        data = {"paths": [_path(i) for i in range(n)]}
        assert validate_path_generation(data) == data
    for n in (0, 1, 4):
        with pytest.raises(AIResponseInvalidError):
            validate_path_generation({"paths": [_path(i) for i in range(n)]})


def test_path_generation_fields_and_title_length():
    with pytest.raises(AIResponseInvalidError):
        validate_path_generation({"paths": [_path(), {"title": "x", "description": "d"}]})
    long_title = dict(_path(), title="one two three four five six seven eight nine")
    with pytest.raises(AIResponseInvalidError):
        validate_path_generation({"paths": [_path(), long_title]})
    eight = dict(_path(), title="one two three four five six seven eight")
    validate_path_generation({"paths": [_path(), eight]})
    with pytest.raises(AIResponseInvalidError):
        validate_path_generation({})


def test_milestone_generation_counts():
    for n in (3, 6):
        data = {"milestones": [_ms(i) for i in range(n)]}
        assert validate_milestone_generation(data) == data
    for n in (2, 7):
        with pytest.raises(AIResponseInvalidError):
            validate_milestone_generation({"milestones": [_ms(i) for i in range(n)]})


def test_milestone_generation_fields():
    base = [_ms(i) for i in range(3)]
    for key in ("title", "description", "order_index", "depends_on"):
        broken = [{k: v for k, v in base[0].items() if k != key}] + base[1:]
        with pytest.raises(AIResponseInvalidError):
            validate_milestone_generation({"milestones": broken})
    with pytest.raises(AIResponseInvalidError):
        validate_milestone_generation(
            {"milestones": [dict(base[0], depends_on=["a"])] + base[1:]}
        )


def test_journey_coaching():
    assert validate_journey_coaching({"response_text": "t", "proposed_changes": []})
    good = {
        "response_text": "t",
        "proposed_changes": [{"type": "ADD_BLOCKER", "data": {"x": 1}}],
    }
    assert validate_journey_coaching(good) == good
    with pytest.raises(AIResponseInvalidError):
        validate_journey_coaching({"response_text": "t"})
    with pytest.raises(AIResponseInvalidError):
        validate_journey_coaching({"proposed_changes": []})
    with pytest.raises(AIResponseInvalidError):
        validate_journey_coaching(
            {"response_text": "t", "proposed_changes": [{"type": "NOPE", "data": {}}]}
        )
    with pytest.raises(AIResponseInvalidError):
        validate_journey_coaching(
            {"response_text": "t", "proposed_changes": [{"type": "REVISE_WISH", "data": []}]}
        )


def test_tolerant_path_generation_normalises():
    from app.ai_schemas import validate_path_generation_tolerant, validate_single_path_tolerant

    five = {"paths": [_path(i) for i in range(5)]}
    assert len(validate_path_generation_tolerant(five)["paths"]) == 3

    twelve = " ".join(f"w{i}" for i in range(12))
    data = {"paths": [dict(_path(0), title=f"  {twelve} "), _path(1)]}
    validate_path_generation_tolerant(data)
    assert data["paths"][0]["title"] == " ".join(f"w{i}" for i in range(8))

    missing = {"paths": [{"title": "a", "description": "d"}, dict(_path(1), why_distinct=5)]}
    validate_path_generation_tolerant(missing)
    assert [p["why_distinct"] for p in missing["paths"]] == ["", ""]

    for bad in (
        {"paths": [_path(0)]},
        {"paths": [_path(0), dict(_path(1), title="  ")]},
        {"paths": [_path(0), dict(_path(1), description="")]},
        {"paths": "x"},
        [],
    ):
        with pytest.raises(AIResponseInvalidError):
            validate_path_generation_tolerant(bad)

    single = {"title": twelve, "description": " d "}
    validate_single_path_tolerant(single)
    assert len(single["title"].split()) == 8 and single["description"] == "d"
