"""Granola meeting notes API — webhook receiver (Zapier) + list/get."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.granola import store_granola_note
from app.database import get_db
from app.models.meeting_note import MeetingNote

router = APIRouter(tags=["meetings"])


@router.post("/meetings/webhook", status_code=201)
async def granola_webhook(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Receive Granola meeting notes from Zapier webhook.

    Accepts any JSON payload — fields are parsed gracefully from the raw Granola format.
    """
    if not payload:
        raise HTTPException(status_code=400, detail="Empty payload")

    note = await store_granola_note(db, payload)
    return {
        "id": str(note.id),
        "title": note.title,
        "meeting_date": note.meeting_date.isoformat() if note.meeting_date else None,
        "status": "stored",
    }


@router.get("/meetings")
async def list_meetings(
    processed: bool | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """List meeting notes, optionally filtered by processed status."""
    query = select(MeetingNote).order_by(MeetingNote.created_at.desc()).limit(50)
    if processed is not None:
        query = query.where(MeetingNote.processed == processed)
    result = await db.execute(query)
    notes = result.scalars().all()
    return [
        {
            "id": str(n.id),
            "title": n.title,
            "participant_names": n.participant_names,
            "meeting_date": n.meeting_date.isoformat() if n.meeting_date else None,
            "processed": n.processed,
            "created_at": n.created_at.isoformat(),
        }
        for n in notes
    ]


@router.get("/meetings/{meeting_id}")
async def get_meeting(
    meeting_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    result = await db.execute(
        select(MeetingNote).where(MeetingNote.id == meeting_id)
    )
    note = result.scalar_one_or_none()
    if not note:
        raise HTTPException(status_code=404, detail="Meeting note not found")
    return {
        "id": str(note.id),
        "granola_id": note.granola_id,
        "title": note.title,
        "participant_names": note.participant_names,
        "summary": note.summary,
        "action_items": note.action_items,
        "transcript_highlights": note.transcript_highlights,
        "topics": note.topics,
        "meeting_date": note.meeting_date.isoformat() if note.meeting_date else None,
        "processed": note.processed,
        "created_at": note.created_at.isoformat(),
        "raw_payload": note.raw_payload,
    }


@router.post("/connectors/granola/test-webhook")
async def test_granola_webhook(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Send a synthetic Granola payload to verify the webhook handler."""
    test_payload = {
        "title": "Test Meeting with Alice",
        "date": "2026-03-04T10:00:00Z",
        "participants": "Alice Smith, Bob Jones",
        "summary": "Discussed Series A fundraising timeline and product roadmap.",
        "action_items": ["Follow up with Alice on term sheet", "Share deck with Bob"],
        "transcript_highlights": [
            "Alice mentioned she's interested in leading the round",
            "Bob asked about the go-to-market strategy",
        ],
    }
    note = await store_granola_note(db, test_payload)
    return {"id": str(note.id), "status": "test note created"}
