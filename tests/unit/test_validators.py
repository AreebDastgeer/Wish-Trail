import pytest
from hypothesis import given, strategies as st

from app.validators import InputValidator, ValidationError


def test_empty_alias_raises():
    with pytest.raises(ValidationError) as exc:
        InputValidator.validate_alias("")
    assert exc.value.field == "alias"


def test_whitespace_alias_raises():
    with pytest.raises(ValidationError):
        InputValidator.validate_alias("   ")


def test_long_alias_raises():
    with pytest.raises(ValidationError):
        InputValidator.validate_alias("a" * 65)


def test_alias_at_limit_passes():
    assert InputValidator.validate_alias("a" * 64) == "a" * 64


def test_script_tag_alias_sanitized():
    result = InputValidator.validate_alias("<script>alert(1)</script>Bob")
    assert "<" not in result and "script" not in result.lower().replace("alert", "")
    assert result.endswith("Bob")


def test_tag_only_alias_raises():
    with pytest.raises(ValidationError):
        InputValidator.validate_alias("<b></b>")


def test_valid_alias_passes():
    assert InputValidator.validate_alias("Wanderer") == "Wanderer"


def test_wish_text_limits():
    assert InputValidator.validate_wish_text("x" * 5000)
    with pytest.raises(ValidationError):
        InputValidator.validate_wish_text("x" * 5001)
    with pytest.raises(ValidationError):
        InputValidator.validate_wish_text("")


def test_progress_note_limits():
    assert InputValidator.validate_progress_note("x" * 1000)
    with pytest.raises(ValidationError):
        InputValidator.validate_progress_note("x" * 1001)
    with pytest.raises(ValidationError):
        InputValidator.validate_progress_note("")


@given(st.text(alphabet=st.characters(blacklist_characters="<>&", blacklist_categories=("Cc", "Cs", "Cf", "Co", "Cn", "Zl", "Zp")), min_size=1, max_size=64))
def test_alias_property_valid_text_roundtrip(text):
    if not text.strip():
        with pytest.raises(ValidationError):
            InputValidator.validate_alias(text)
    else:
        assert InputValidator.validate_alias(text) == text.strip()
