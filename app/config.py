"""Application configuration (standard library only).

Environment variables are read when a config class is instantiated, not at
import time. Blank or whitespace-only values are treated as unset.
"""

import os
import secrets
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


def _env(name):
    """Return the stripped value of an environment variable, or None if blank/unset."""
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _env_positive_int(name, default):
    raw = _env(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _normalise_db_url(url):
    """Rewrite the legacy postgres:// scheme to postgresql://."""
    if url and url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


class _BaseConfig:
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    DEBUG = False
    # Remove Flask-WTF's 1 hour token age limit so a page left open does not
    # fail on submit. The token is still bound to the raw CSRF value stored in
    # the signed session cookie, so cross-site requests still fail; only the
    # age check is dropped. CSRF protection and strict Referer checks stay on.
    WTF_CSRF_TIME_LIMIT = None

    def __init__(self):
        self.GEMINI_API_KEY = _env("GEMINI_API_KEY")
        self.GEMINI_MODEL = _env("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        self.AI_CALLS_PER_SESSION_MAX = _env_positive_int("AI_CALLS_PER_SESSION_MAX", 50)
        self.AI_CALLS_PER_HOUR_MAX = _env_positive_int("AI_CALLS_PER_HOUR_MAX", 20)


class DevelopmentConfig(_BaseConfig):
    DEBUG = True

    def __init__(self):
        super().__init__()
        # A random key per process is fine locally; sessions reset on restart.
        self.SECRET_KEY = _env("FLASK_SECRET_KEY") or secrets.token_hex(32)
        self.SQLALCHEMY_DATABASE_URI = (
            _normalise_db_url(_env("DATABASE_URL")) or f"sqlite:///{(_REPO_ROOT / 'app.db').as_posix()}"
        )


class ProductionConfig(_BaseConfig):
    DEBUG = False

    def __init__(self):
        super().__init__()
        self.SECRET_KEY = _env("FLASK_SECRET_KEY")
        self.SQLALCHEMY_DATABASE_URI = _normalise_db_url(_env("DATABASE_URL"))

    @classmethod
    def validate(cls):
        """Raise RuntimeError if required variables are missing.

        Not called automatically; the app factory (Task 2.1) calls it.
        """
        required = ("FLASK_SECRET_KEY", "DATABASE_URL", "GEMINI_API_KEY")
        missing = [name for name in required if _env(name) is None]
        if missing:
            raise RuntimeError(
                "Missing required environment variables: " + ", ".join(missing)
            )


config_by_name = {"development": DevelopmentConfig, "production": ProductionConfig}
