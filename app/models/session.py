"""UserSession model. Only a SHA-256 hash of the session token is ever stored."""

import hashlib
import hmac
import uuid
from datetime import datetime, timezone

from sqlalchemy import CHAR, DateTime, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


def _utcnow():
    return datetime.now(timezone.utc)


class UserSession(db.Model):
    __tablename__ = "user_session"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    alias: Mapped[str] = mapped_column(String(64), nullable=False)
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    def verify_token(self, raw_token: str) -> bool:
        """Constant-time comparison of sha256(raw_token) against the stored hash."""
        digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest, self.token_hash)
