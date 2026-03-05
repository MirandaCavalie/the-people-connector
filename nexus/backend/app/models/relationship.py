import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class ContactRelationship(Base):
    __tablename__ = "contact_relationships"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # Canonical ordering enforced by check constraint: contact_a_id < contact_b_id
    # This prevents duplicate (A,B) and (B,A) rows for undirected relationships
    contact_a_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False
    )
    contact_b_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False
    )
    relationship_type: Mapped[str | None] = mapped_column(
        String(50)
    )  # co_investor, portfolio, mentor_mentee, introduced_by, co_mentioned, same_deal
    strength: Mapped[float] = mapped_column(Float, default=0.0)
    detected_via: Mapped[str | None] = mapped_column(
        String(50)
    )  # conversation, granola, enrichment, manual
    context: Mapped[str | None] = mapped_column(Text)
    last_interaction: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    contact_a: Mapped["Contact"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Contact",
        back_populates="relationships_as_a",
        foreign_keys=[contact_a_id],
    )
    contact_b: Mapped["Contact"] = relationship(  # type: ignore[name-defined]  # noqa: F821
        "Contact",
        back_populates="relationships_as_b",
        foreign_keys=[contact_b_id],
    )

    __table_args__ = (
        # Enforce canonical ordering to prevent (A,B) and (B,A) duplicates
        CheckConstraint("contact_a_id < contact_b_id", name="ck_relationship_canonical_order"),
        Index("idx_relationships_a", "contact_a_id"),
        Index("idx_relationships_b", "contact_b_id"),
        Index("idx_relationships_type", "relationship_type"),
        # Unique on canonical pair
        Index("idx_relationships_unique_pair", "contact_a_id", "contact_b_id", unique=True),
    )
