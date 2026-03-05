"""Granola connector — webhook receiver (Zapier → FastAPI) and pending note fetcher."""

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import NormalizedMessage
from app.models.meeting_note import MeetingNote

logger = logging.getLogger(__name__)


def parse_granola_payload(payload: dict) -> dict:
    """Parse and normalize a Zapier/Granola webhook payload.

    Handles missing fields gracefully — Granola payloads vary significantly.
    """
    # Attempt to extract a stable ID for deduplication
    granola_id: str | None = (
        payload.get("id")
        or payload.get("granola_id")
        or payload.get("meeting_id")
    )

    # Parse meeting date — try multiple field names
    meeting_date: datetime | None = None
    for date_field in ("date", "meeting_date", "start_time", "created_at"):
        raw_date = payload.get(date_field)
        if raw_date:
            try:
                if isinstance(raw_date, (int, float)):
                    meeting_date = datetime.fromtimestamp(raw_date, tz=timezone.utc)
                else:
                    from dateutil import parser as dateutil_parser
                    meeting_date = dateutil_parser.parse(str(raw_date))
                    if meeting_date.tzinfo is None:
                        meeting_date = meeting_date.replace(tzinfo=timezone.utc)
                break
            except Exception:
                continue

    # Normalize action_items — can be string, list, or dict
    action_items_raw = payload.get("action_items", [])
    if isinstance(action_items_raw, str):
        action_items = [{"text": line.strip()} for line in action_items_raw.splitlines() if line.strip()]
    elif isinstance(action_items_raw, list):
        action_items = [
            item if isinstance(item, dict) else {"text": str(item)}
            for item in action_items_raw
        ]
    else:
        action_items = []

    # Normalize transcript_highlights — can be string or list
    highlights_raw = payload.get("transcript_highlights", [])
    if isinstance(highlights_raw, str):
        transcript_highlights = [{"text": line.strip()} for line in highlights_raw.splitlines() if line.strip()]
    elif isinstance(highlights_raw, list):
        transcript_highlights = [
            h if isinstance(h, dict) else {"text": str(h)}
            for h in highlights_raw
        ]
    else:
        transcript_highlights = []

    # Normalize participants — can be string (comma-separated), list of strings, or list of dicts
    participants_raw = payload.get("participants", [])
    if isinstance(participants_raw, str):
        participant_names = [p.strip() for p in participants_raw.split(",") if p.strip()]
    elif isinstance(participants_raw, list):
        participant_names = []
        for p in participants_raw:
            if isinstance(p, dict):
                name = p.get("name") or p.get("email") or str(p)
                participant_names.append(name)
            else:
                participant_names.append(str(p))
    else:
        participant_names = []

    return {
        "granola_id": granola_id,
        "title": payload.get("title") or payload.get("meeting_title"),
        "summary": payload.get("summary") or payload.get("notes"),
        "action_items": action_items,
        "transcript_highlights": transcript_highlights,
        "participant_names": participant_names,
        "meeting_date": meeting_date,
        "raw_payload": payload,
    }


async def store_granola_note(session: AsyncSession, payload: dict) -> MeetingNote:
    """Store a Granola webhook payload as a MeetingNote. Deduplicates on granola_id."""
    parsed = parse_granola_payload(payload)
    granola_id = parsed["granola_id"]

    # Dedup: if granola_id exists, return existing note
    if granola_id:
        existing = await session.execute(
            select(MeetingNote).where(MeetingNote.granola_id == granola_id)
        )
        note = existing.scalar_one_or_none()
        if note:
            logger.info("Granola: skipping duplicate note (granola_id=%s)", granola_id)
            return note

    note = MeetingNote(
        id=uuid.uuid4(),
        granola_id=granola_id,
        title=parsed["title"],
        participant_names=parsed["participant_names"],
        summary=parsed["summary"],
        action_items=parsed["action_items"],
        transcript_highlights=parsed["transcript_highlights"],
        meeting_date=parsed["meeting_date"],
        raw_payload=parsed["raw_payload"],
        processed=False,
    )
    session.add(note)
    await session.commit()
    await session.refresh(note)
    logger.info("Granola: stored meeting note id=%s title=%r", note.id, note.title)
    return note


async def fetch_pending_granola_notes(session: AsyncSession) -> list[NormalizedMessage]:
    """Return unprocessed Granola notes as NormalizedMessages for the LangGraph pipeline."""
    result = await session.execute(
        select(MeetingNote).where(MeetingNote.processed == False)  # noqa: E712
    )
    notes: list[MeetingNote] = list(result.scalars().all())

    messages: list[NormalizedMessage] = []
    for note in notes:
        # Build a content string from the note's components
        parts = []
        if note.title:
            parts.append(f"Meeting: {note.title}")
        if note.summary:
            parts.append(f"Summary: {note.summary}")
        if note.action_items:
            items_text = "\n".join(
                f"- {item.get('text', str(item))}" for item in note.action_items
            )
            parts.append(f"Action items:\n{items_text}")
        if note.transcript_highlights:
            highlights_text = "\n".join(
                f"- {h.get('text', str(h))}" for h in note.transcript_highlights
            )
            parts.append(f"Highlights:\n{highlights_text}")

        content = "\n\n".join(parts) if parts else "(empty note)"
        sent_at = (note.meeting_date or note.created_at).isoformat()

        messages.append(
            NormalizedMessage(
                channel="granola",
                channel_msg_id=str(note.id),
                sender_name="granola",
                sender_id="granola",
                content=content,
                sent_at=sent_at,
                metadata={
                    "meeting_note_id": str(note.id),
                    "title": note.title,
                    "participants": note.participant_names,
                    "action_items": note.action_items,
                },
            )
        )

    return messages
