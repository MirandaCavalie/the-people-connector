import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str | None] = mapped_column(Text)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )

    # AI Classification
    contact_type: Mapped[str] = mapped_column(String(50), default="unknown", nullable=False)
    contact_types: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    type_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    signals: Mapped[dict] = mapped_column(JSONB, default=dict)

    # Profile
    bio: Mapped[str | None] = mapped_column(Text)
    avatar_url: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    topics: Mapped[list] = mapped_column(ARRAY(Text), default=list)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))

    # Type-weighted scoring
    relationship_score: Mapped[float] = mapped_column(Float, default=0.0)
    sentiment_avg: Mapped[float] = mapped_column(Float, default=0.0)
    contact_frequency: Mapped[int] = mapped_column(Integer, default=0)
    trend: Mapped[str] = mapped_column(String(20), default="stable")
    score_breakdown: Mapped[dict] = mapped_column(JSONB, default=dict)

    # Enrichment
    linkedin_url: Mapped[str | None] = mapped_column(Text)
    twitter_url: Mapped[str | None] = mapped_column(Text)
    crunchbase_url: Mapped[str | None] = mapped_column(Text)
    enrichment_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    last_enriched: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Source tracking
    source_channel: Mapped[str | None] = mapped_column(String(50))
    first_contact: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_contact: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    organization: Mapped["Organization | None"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Organization", back_populates="contacts"
    )
    messages: Mapped[list["Message"]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Message", back_populates="sender", foreign_keys="Message.sender_id"
    )
    relationships_as_a: Mapped[list["ContactRelationship"]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "ContactRelationship",
        back_populates="contact_a",
        foreign_keys="ContactRelationship.contact_a_id",
    )
    relationships_as_b: Mapped[list["ContactRelationship"]] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "ContactRelationship",
        back_populates="contact_b",
        foreign_keys="ContactRelationship.contact_b_id",
    )

    __table_args__ = (
        Index(
            "idx_contacts_embedding",
            "embedding",
            postgresql_using="ivfflat",
            postgresql_with={"lists": 100},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("idx_contacts_type_score", "contact_type", "relationship_score"),
        Index("idx_contacts_tags", "tags", postgresql_using="gin"),
    )
