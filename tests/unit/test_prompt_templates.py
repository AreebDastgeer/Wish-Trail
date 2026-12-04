"""Unit tests for AI prompt templates (task 6.1)."""
import json
import re
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "app" / "prompts"

WISH = {"goal": "Learn piano", "motivation": "Joy", "constraints": "Evenings", "resources": "Keyboard"}
PATH = {"title": "Self study", "description": "Apps and videos"}

CONTEXTS = {
    "wish_discovery": {
        "conversation_history": [{"role": "user", "content": "I want to play piano"}],
        "turn_count": 1,
    },
    "sufficiency_check": {"wish_summary_fields": WISH},
    "path_generation": {"wish_summary": WISH},
    "milestone_generation": {"wish_summary": WISH, "selected_path": PATH},
    "journey_coaching": {
        "journey_context": {
            "current_wish": "Learn piano",
            "milestones": [{"order_index": 0, "title": "Scales", "completed": False}],
        },
        "blocker_description": "No time",
    },
}


def _env():
    return Environment(loader=FileSystemLoader(str(PROMPTS_DIR)))


@pytest.mark.parametrize("name", sorted(CONTEXTS))
def test_template_renders_with_minimal_context(name):
    out = _env().get_template(f"{name}.jinja2").render(**CONTEXTS[name])
    assert out.strip()
    assert "{{" not in out and "{%" not in out


@pytest.mark.parametrize("name", sorted(CONTEXTS))
def test_template_has_no_undeclared_alias_or_pii_variables(name):
    src = (PROMPTS_DIR / f"{name}.jinja2").read_text(encoding="utf-8")
    for banned in ("alias", "token", "session", "email"):
        assert not re.search(r"\{\{[^}]*\b" + banned, src)


def test_wish_discovery_with_empty_history_renders():
    out = _env().get_template("wish_discovery.jinja2").render(
        conversation_history=[], turn_count=0
    )
    assert "no messages yet" in out


def test_user_text_appears_in_render():
    out = _env().get_template("journey_coaching.jinja2").render(
        **CONTEXTS["journey_coaching"]
    )
    assert "No time" in out
