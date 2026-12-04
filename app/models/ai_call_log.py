"""AICallLog: one row per outbound AI call, used by QuotaGuard. Stores no prompt content."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class AICallLog(db.Model):
    __tablename__ = "ai_call_log"
    __table_args__ = (
        Index("ix_ai_call_log_session_id_called_at", "session_id", "called_at"),
        Index("ix_ai_call_log_called_at", "called_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("user_session.id"), nullable=False
    )
    called_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
