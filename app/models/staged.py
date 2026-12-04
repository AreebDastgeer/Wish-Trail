"""Temporary staging models. No PII or prompt content is stored here."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class StagedMilestones(db.Model):
    """AI-proposed milestones awaiting user confirmation; one record per journey.

    Deleted when milestones are confirmed or the journey moves past COMMITMENT.
    """

    __tablename__ = "staged_milestones"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    journey_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journey.id"), unique=True, nullable=False
    )
    milestones_json: Mapped[str] = mapped_column(Text, nullable=False)
    revision_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class StagedProposal(db.Model):
    """Single-use AI-proposed change; `id` is the unguessable proposal identifier."""

    __tablename__ = "staged_proposal"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    journey_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journey.id"), nullable=False
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("user_session.id"), nullable=False
    )
    # ADD_MILESTONE, COMPLETE_MILESTONE, REVISE_WISH, ADD_BLOCKER
    change_type: Mapped[str] = mapped_column(String(40), nullable=False)
    change_data: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    consumed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
