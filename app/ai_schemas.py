"""Schema validators for structured AI output.

Each validator returns the data unchanged on success and raises
AIResponseInvalidError (a ValueError, so AIService retries) on failure.
"""

CHANGE_TYPES = ("ADD_MILESTONE", "COMPLETE_MILESTONE", "REVISE_WISH", "ADD_BLOCKER")
MAX_PATH_TITLE_WORDS = 8


class AIResponseInvalidError(ValueError):
    """AI output did not match the expected schema."""


def _fail(message):
    raise AIResponseInvalidError(message)


def _require_dict(data, what="response"):
    if not isinstance(data, dict):
        _fail(f"{what} must be an object")
    return data


def _require_str(obj, key, what):
    value = obj.get(key)
    if not isinstance(value, str):
        _fail(f"{what}.{key} must be a string")
    return value


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(obj, key, what):
    value = obj.get(key)
    if not _is_int(value):
        _fail(f"{what}.{key} must be an integer")
    return value


def _require_list(obj, key, what):
    value = obj.get(key)
    if not isinstance(value, list):
        _fail(f"{what}.{key} must be a list")
    return value


def validate_wish_discovery_turn(data):
    _require_dict(data)
    _require_str(data, "ai_response", "response")
    score = _require_int(data, "sufficiency_score", "response")
    if not 0 <= score <= 100:
        _fail("sufficiency_score must be between 0 and 100")
    if not isinstance(data.get("ready_to_proceed"), bool):
        _fail("ready_to_proceed must be a boolean")
    return data


def validate_path_generation(data):
    _require_dict(data)
    paths = _require_list(data, "paths", "response")
    if not 2 <= len(paths) <= 3:
        _fail("paths must contain 2 to 3 items")
    for i, item in enumerate(paths):
        what = f"paths[{i}]"
        _require_dict(item, what)
        title = _require_str(item, "title", what)
        if len(title.split()) > MAX_PATH_TITLE_WORDS:
            _fail(f"{what}.title must be at most {MAX_PATH_TITLE_WORDS} words")
        _require_str(item, "description", what)
        _require_str(item, "why_distinct", what)
    return data


def validate_single_path(data):
    """A single path: {title, description}."""
    _require_dict(data)
    title = _require_str(data, "title", "response")
    if not title.strip() or len(title.split()) > MAX_PATH_TITLE_WORDS:
        _fail(f"title must be 1 to {MAX_PATH_TITLE_WORDS} words")
    if not _require_str(data, "description", "response").strip():
        _fail("description must not be empty")
    return data


def _trim_title(title):
    """Strip and cut a title to MAX_PATH_TITLE_WORDS words."""
    return " ".join(title.split()[:MAX_PATH_TITLE_WORDS])


def normalize_path_generation(data):
    """Repair cosmetic drift in place; unusable shapes are left for the validator."""
    if not isinstance(data, dict) or not isinstance(data.get("paths"), list):
        return data
    del data["paths"][3:]
    for item in data["paths"]:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("title"), str):
            item["title"] = _trim_title(item["title"])
        if isinstance(item.get("description"), str):
            item["description"] = item["description"].strip()
        why = item.get("why_distinct")
        item["why_distinct"] = why.strip() if isinstance(why, str) else ""
    return data


def normalize_single_path(data):
    if not isinstance(data, dict):
        return data
    if isinstance(data.get("title"), str):
        data["title"] = _trim_title(data["title"])
    if isinstance(data.get("description"), str):
        data["description"] = data["description"].strip()
    return data


def validate_path_generation_tolerant(data):
    """Normalise cosmetic drift, then apply the strict path_generation checks."""
    normalize_path_generation(data)
    validate_path_generation(data)
    for i, item in enumerate(data["paths"]):
        if not item["title"] or not item["description"]:
            _fail(f"paths[{i}] title and description must not be empty")
    return data


def validate_single_path_tolerant(data):
    normalize_single_path(data)
    return validate_single_path(data)


def validate_milestone_generation(data):
    _require_dict(data)
    milestones = _require_list(data, "milestones", "response")
    if not 3 <= len(milestones) <= 6:
        _fail("milestones must contain 3 to 6 items")
    for i, item in enumerate(milestones):
        what = f"milestones[{i}]"
        _require_dict(item, what)
        _require_str(item, "title", what)
        _require_str(item, "description", what)
        _require_int(item, "order_index", what)
        deps = _require_list(item, "depends_on", what)
        if not all(_is_int(d) for d in deps):
            _fail(f"{what}.depends_on must contain only integers")
    return data


def validate_journey_coaching(data):
    _require_dict(data)
    _require_str(data, "response_text", "response")
    changes = _require_list(data, "proposed_changes", "response")
    for i, change in enumerate(changes):
        what = f"proposed_changes[{i}]"
        _require_dict(change, what)
        if change.get("type") not in CHANGE_TYPES:
            _fail(f"{what}.type must be one of {', '.join(CHANGE_TYPES)}")
        if not isinstance(change.get("data"), dict):
            _fail(f"{what}.data must be an object")
    return data
