import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id"), nullable=True
    )
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(50), nullable=False)
    # Nullable: Granola notes have no stable channel_msg_id until assigned
    channel_msg_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))

    # AI extraction results
    entities: Mapped[list] = mapped_column(JSONB, default=list)
    sentiment: Mapped[float | None] = mapped_column(Float)
    topics: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    intent: Mapped[str | None] = mapped_column(String(50))

    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    conversation: Mapped["Conversation | None"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Conversation", back_populates="messages"
    )
    sender: Mapped["Contact | None"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Contact", back_populates="messages", foreign_keys=[sender_id]
    )

    __table_args__ = (
        # Dedup: only apply unique constraint when channel_msg_id is NOT NULL
        # (each NULL is treated as distinct in PostgreSQL unique indexes)
        Index(
            "idx_messages_dedup",
            "channel",
            "channel_msg_id",
            unique=True,
            postgresql_where=Text("channel_msg_id IS NOT NULL"),
        ),
        Index(
            "idx_messages_unprocessed",
            "processed",
            postgresql_where=Text("NOT processed"),
        ),
        Index("idx_messages_sent_at", "sent_at"),
    )
