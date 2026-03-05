"""Persister node — writes pipeline results to PostgreSQL."""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.state import ContactProfile, NexusState
from app.models.contact import Contact
from app.models.meeting_note import MeetingNote
from app.models.message import Message

logger = logging.getLogger(__name__)


async def _upsert_contacts(
    session: AsyncSession, classified_contacts: list[ContactProfile]
) -> dict[str, uuid.UUID]:
    """Upsert contacts by name, return name → DB UUID map."""
    name_to_id: dict[str, uuid.UUID] = {}
    now = datetime.now(timezone.utc)

    for profile in classified_contacts:
        # Check if contact exists by name (simple dedup for Phase 1)
        result = await session.execute(
            select(Contact).where(Contact.name == profile["name"])
        )
        contact = result.scalar_one_or_none()

        if contact:
            # Update existing contact
            contact.contact_type = profile["contact_type"]
            contact.contact_types = profile["contact_types"]
            contact.type_confidence = profile["type_confidence"]
            contact.signals = {**contact.signals, **profile["signals"]}
            if profile["org"]:
                contact.role = profile["role"]
            contact.updated_at = now
            contact.last_contact = now
        else:
            # Create new contact
            contact = Contact(
                id=uuid.uuid4(),
                name=profile["name"],
                role=profile["role"],
                contact_type=profile["contact_type"],
                contact_types=profile["contact_types"],
                type_confidence=profile["type_confidence"],
                signals=profile["signals"],
                source_channel=profile["channels"][0] if profile["channels"] else None,
                last_contact=now,
            )
            session.add(contact)

        name_to_id[profile["name"]] = contact.id

    await session.flush()
    return name_to_id


async def _upsert_messages(
    session: AsyncSession,
    extractions: list[dict[str, Any]],
    name_to_contact_id: dict[str, uuid.UUID],
) -> int:
    """Insert messages with dedup on (channel, channel_msg_id)."""
    inserted = 0

    for ext in extractions:
        channel_msg_id = ext.get("channel_msg_id")
        if not channel_msg_id:
            continue

        # Check existing
        result = await session.execute(
            select(Message).where(
                Message.channel == ext["channel"],
                Message.channel_msg_id == channel_msg_id,
            )
        )
        if result.scalar_one_or_none():
            continue  # Already stored

        sender_id = name_to_contact_id.get(ext["sender_name"])
        sent_at = datetime.fromisoformat(ext["sent_at"])
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=timezone.utc)

        msg = Message(
            id=uuid.uuid4(),
            sender_id=sender_id,
            channel=ext["channel"],
            channel_msg_id=channel_msg_id,
            content=ext["content"],
            entities=ext.get("entities", []),
            sentiment=ext.get("sentiment"),
            topics=ext.get("topics", []),
            intent=ext.get("intent"),
            sent_at=sent_at,
            processed=True,
        )
        session.add(msg)
        inserted += 1

    await session.flush()
    return inserted


async def _mark_granola_processed(
    session: AsyncSession, granola_notes: list[dict[str, Any]]
) -> None:
    """Mark Granola meeting notes as processed."""
    for note_msg in granola_notes:
        note_id_str = note_msg.get("metadata", {}).get("meeting_note_id")
        if not note_id_str:
            continue
        try:
            note_id = uuid.UUID(note_id_str)
        except ValueError:
            continue
        result = await session.execute(
            select(MeetingNote).where(MeetingNote.id == note_id)
        )
        note = result.scalar_one_or_none()
        if note:
            note.processed = True


async def persister_node(state: NexusState, db_session: AsyncSession) -> dict[str, Any]:
    """Write all pipeline results to PostgreSQL."""
    classified = state.get("classified_contacts", [])
    extractions = state.get("extracted_entities", [])
    granola_notes = state.get("granola_notes", [])

    try:
        # 1. Upsert contacts
        name_to_id = await _upsert_contacts(db_session, classified)
        logger.info("Persister: upserted %d contacts", len(name_to_id))

        # 2. Insert messages (with dedup)
        inserted_count = await _upsert_messages(db_session, extractions, name_to_id)
        logger.info("Persister: inserted %d new messages", inserted_count)

        # 3. Mark Granola notes as processed
        await _mark_granola_processed(db_session, granola_notes)

        await db_session.commit()

    except Exception as exc:
        await db_session.rollback()
        error = f"Persister: DB error: {exc}"
        logger.error(error)
        return {
            "processing_errors": [error],
            "batch_metadata": {
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "persister_status": "error",
            },
        }

    return {
        "batch_metadata": {
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "contacts_upserted": len(name_to_id),
            "messages_inserted": inserted_count,
            "persister_status": "ok",
        },
    }
