import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    channel_id: Mapped[str] = mapped_column(Text, nullable=False)
    participants: Mapped[list] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    summary: Mapped[str | None] = mapped_column(Text)
    topic_tags: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    first_message: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    messages: Mapped[list["Message"]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Message", back_populates="conversation"
    )
