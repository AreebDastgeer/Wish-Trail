"""Path model."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class PathStatus(enum.Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


class Path(db.Model):
    __tablename__ = "path"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    journey_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("journey.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    requirements_text: Mapped[str] = mapped_column(Text, nullable=False)
    challenges_text: Mapped[str] = mapped_column(Text, nullable=False)
    # "weeks" / "months" / "years"
    time_horizon: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[PathStatus] = mapped_column(
        Enum(PathStatus, name="path_status"),
        nullable=False,
        default=PathStatus.PENDING,
    )
    generation_batch: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
