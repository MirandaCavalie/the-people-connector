import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class MeetingNote(Base):
    __tablename__ = "meeting_notes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Dedup key from Granola/Zapier — may be absent; use title+date as fallback
    granola_id: Mapped[str | None] = mapped_column(Text, unique=True, nullable=True)
    title: Mapped[str | None] = mapped_column(Text)
    # Participant contact UUIDs — stored as array, no FK constraint for flexibility
    participants: Mapped[list] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    # Participant names as received from Zapier (before contact resolution)
    participant_names: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    summary: Mapped[str | None] = mapped_column(Text)
    action_items: Mapped[list] = mapped_column(JSONB, default=list)
    transcript_highlights: Mapped[list] = mapped_column(JSONB, default=list)
    topics: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))
    meeting_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Raw payload from Zapier — preserves all fields even unknown ones
    raw_payload: Mapped[dict] = mapped_column(JSONB, default=dict)
