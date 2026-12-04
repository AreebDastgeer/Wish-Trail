"""Input validation and sanitization for user-supplied text."""
import bleach


class ValidationError(Exception):
    """Raised when user input fails validation."""

    def __init__(self, field, message):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


class InputValidator:
    ALIAS_MAX = 64
    WISH_MAX = 5000
    NOTE_MAX = 1000

    @staticmethod
    def sanitize(text):
        """Strip all HTML tags (and comments) from text."""
        if text is None:
            return ""
        return bleach.clean(str(text), tags=[], attributes={}, strip=True, strip_comments=True)

    @classmethod
    def _validate(cls, field, text, max_len):
        if not isinstance(text, str):
            raise ValidationError(field, f"{field} is required.")
        # bleach escapes &, <, > in output; unescape plain-text entities for storage
        cleaned = cls.sanitize(text).strip()
        cleaned = cleaned.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        if not cleaned:
            raise ValidationError(field, f"{field} must not be empty.")
        if len(cleaned) > max_len:
            raise ValidationError(field, f"{field} must be at most {max_len} characters.")
        return cleaned

    @classmethod
    def validate_alias(cls, text):
        return cls._validate("alias", text, cls.ALIAS_MAX)

    @classmethod
    def validate_wish_text(cls, text):
        return cls._validate("wish_text", text, cls.WISH_MAX)

    @classmethod
    def validate_progress_note(cls, text):
        return cls._validate("progress_note", text, cls.NOTE_MAX)
