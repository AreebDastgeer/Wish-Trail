"""Journey and WishRevision models."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class JourneyStatus(enum.Enum):
    WISH_DISCOVERY = "WISH_DISCOVERY"
    PATH_DISCOVERY = "PATH_DISCOVERY"
    COMMITMENT = "COMMITMENT"
    JOURNEY = "JOURNEY"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"


class Journey(db.Model):
    __tablename__ = "journey"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("user_session.id"), nullable=False, index=True
    )
    status: Mapped[JourneyStatus] = mapped_column(
        Enum(JourneyStatus, name="journey_status"),
        nullable=False,
        default=JourneyStatus.WISH_DISCOVERY,
    )
    # Write-once: set only via the service layer while NULL.
    original_wish: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_wish: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Circular FK with Path.journey_id; use_alter defers constraint creation.
    active_path_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("path.id", use_alter=True, name="fk_journey_active_path_id"),
        nullable=True,
    )
    discovery_turn_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    # JSON-serialised array of dialogue turns.
    discovery_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    wish_plan_divergence: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class WishRevision(db.Model):
    """Append-only log of wish wordings."""

    __tablename__ = "wish_revision"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    journey_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journey.id"), nullable=False, index=True
    )
    wish_text: Mapped[str] = mapped_column(Text, nullable=False)
    revision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
