"""Milestone, ProgressNote, Blocker, and ProgressLog models."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class ProgressLogType(enum.Enum):
    MILESTONE_COMPLETE = "MILESTONE_COMPLETE"
    BLOCKER_REPORTED = "BLOCKER_REPORTED"
    BLOCKER_RESOLVED = "BLOCKER_RESOLVED"
    WISH_REVISED = "WISH_REVISED"
    PATH_CHANGED = "PATH_CHANGED"
    PLAN_REVISED = "PLAN_REVISED"
    JOURNEY_COMPLETED = "JOURNEY_COMPLETED"
    JOURNEY_ARCHIVED = "JOURNEY_ARCHIVED"
    COACHING_CHANGE_APPLIED = "COACHING_CHANGE_APPLIED"


class Milestone(db.Model):
    __tablename__ = "milestone"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    journey_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journey.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rough_duration: Mapped[str] = mapped_column(String(100), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    # List of order_index values this milestone depends on.
    depends_on: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class ProgressNote(db.Model):
    """Milestone-scoped completion note. Append-only."""

    __tablename__ = "progress_note"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    milestone_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("milestone.id"), nullable=False, index=True
    )
    note_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class Blocker(db.Model):
    """Mutable only via `resolved` / `resolved_at`."""

    __tablename__ = "blocker"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    milestone_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("milestone.id"), nullable=False, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class ProgressLog(db.Model):
    """Journey-wide event log. Append-only."""

    __tablename__ = "progress_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    journey_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journey.id"), nullable=False, index=True
    )
    # One of ProgressLogType values; validated in the service layer.
    entry_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # JSON-serialised detail.
    entry_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
