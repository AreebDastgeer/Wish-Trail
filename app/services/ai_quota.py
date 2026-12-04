"""QuotaGuard: per-session and global hourly limits on AI calls."""

from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import func, select, text

from app.extensions import db
from app.models import AICallLog, UserSession
from app.services.journey_service import _as_uuid

QUOTA_MESSAGE = (
    "The stars are resting for now. The wishing well has given all it can "
    "for the moment. Please return a little later and your trail will "
    "continue."
)

_HOUR_LOCK_KEY = 726_001  # arbitrary Postgres advisory-lock key


class QuotaExhaustedError(Exception):
    """Raised when a session or global AI call limit has been reached."""

    def __init__(self, message=QUOTA_MESSAGE):
        super().__init__(message)
        self.message = message


def _utcnow() -> datetime:
    """Naive UTC timestamp, matching the timezone-less DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class QuotaGuard:
    @staticmethod
    def _lock(session_uuid):
        """Serialise concurrent checks. SQLite already serialises writers."""
        if db.session.get_bind().dialect.name == "postgresql":
            db.session.execute(
                text("SELECT pg_advisory_xact_lock(:k)"), {"k": _HOUR_LOCK_KEY}
            )
            db.session.execute(
                select(UserSession.id)
                .where(UserSession.id == session_uuid)
                .with_for_update()
            )

    @staticmethod
    def check_and_record(session_id):
        """Atomically verify both limits, then record one call. Raises QuotaExhaustedError."""
        sid = _as_uuid(session_id)
        session_max = current_app.config["AI_CALLS_PER_SESSION_MAX"]
        hour_max = current_app.config["AI_CALLS_PER_HOUR_MAX"]
        try:
            QuotaGuard._lock(sid)
            session_count = db.session.scalar(
                select(func.count()).select_from(AICallLog).where(AICallLog.session_id == sid)
            )
            cutoff = _utcnow() - timedelta(hours=1)
            hour_count = db.session.scalar(
                select(func.count()).select_from(AICallLog).where(AICallLog.called_at > cutoff)
            )
            if session_count >= session_max or hour_count >= hour_max:
                db.session.rollback()
                raise QuotaExhaustedError()
            db.session.add(AICallLog(session_id=sid, called_at=_utcnow()))
            db.session.commit()
        except QuotaExhaustedError:
            raise
        except Exception:
            db.session.rollback()
            raise

    @staticmethod
    def record_attempt(session_id):
        """Insert one AICallLog row without checking limits."""
        sid = _as_uuid(session_id)
        try:
            db.session.add(AICallLog(session_id=sid, called_at=_utcnow()))
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
