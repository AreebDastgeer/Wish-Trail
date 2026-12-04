"""Guards that requirements.txt installs the driver SQLAlchemy picks for postgresql://."""
import re
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import DevelopmentConfig, ProductionConfig

ROOT = Path(__file__).resolve().parents[2]
NEON_LIKE = "postgresql://user:pw@example.invalid/db?sslmode=require&channel_binding=require"


def _requirement_names():
    names = set()
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(re.split(r"[\[=<>~! ]", line, maxsplit=1)[0].lower())
    return names


def test_default_postgresql_driver_is_in_requirements():
    driver = make_url(NEON_LIKE).get_dialect().driver
    assert driver in _requirement_names(), (
        f"SQLAlchemy uses '{driver}' for postgresql:// but requirements.txt lacks it"
    )


def test_legacy_postgres_scheme_is_normalised(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", NEON_LIKE.replace("postgresql://", "postgres://", 1))
    assert DevelopmentConfig().SQLALCHEMY_DATABASE_URI == NEON_LIKE
    assert ProductionConfig().SQLALCHEMY_DATABASE_URI == NEON_LIKE
