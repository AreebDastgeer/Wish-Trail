"""Session token generation and lookup. Only SHA-256 hashes of tokens are stored."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models.session import UserSession

SESSION_LIFETIME_DAYS = 90


def _utcnow() -> datetime:
    """Naive UTC timestamp, matching the timezone-less DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class SessionService:
    @staticmethod
    def create_session(alias: str):
        """Create a session and return ``(session_id, raw_token)``.

        The raw token is returned to the caller once and never stored or logged.
        """
        raw_token = secrets.token_hex(32)
        session = UserSession(
            alias=alias,
            token_hash=_hash(raw_token),
            expires_at=_utcnow() + timedelta(days=SESSION_LIFETIME_DAYS),
        )
        db.session.add(session)
        db.session.commit()
        return session.id, raw_token

    @staticmethod
    def resolve_session(raw_token):
        """Return the unexpired UserSession matching the token, else None."""
        if not isinstance(raw_token, str) or not raw_token:
            return None
        return db.session.execute(
            db.select(UserSession).where(
                UserSession.token_hash == _hash(raw_token),
                UserSession.expires_at > _utcnow(),
            )
        ).scalar_one_or_none()

    @staticmethod
    def touch_session(session_id) -> None:
        """Update ``last_seen_at`` for the session."""
        session = db.session.get(UserSession, session_id)
        if session is not None:
            session.last_seen_at = _utcnow()
            db.session.commit()
