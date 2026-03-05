"""Batch run API — manual trigger and status endpoints."""

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.batch_run import BatchRun

router = APIRouter(tags=["batch"])


@router.post("/batch/run", status_code=202)
async def trigger_batch(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Trigger a manual batch run of the full Nexus pipeline.

    Returns immediately with batch_id; the graph runs synchronously for Phase 1
    (Phase 2 will make this async with background tasks).
    """
    graph = getattr(request.app.state, "graph", None)
    if graph is None:
        raise HTTPException(status_code=503, detail="LangGraph not initialized")

    # Create batch run record
    batch_run = BatchRun(
        id=uuid.uuid4(),
        status="running",
        langgraph_thread_id=None,
    )
    db.add(batch_run)
    await db.commit()
    await db.refresh(batch_run)

    thread_id = str(batch_run.id)
    batch_run.langgraph_thread_id = thread_id
    await db.commit()

    try:
        # Initial state — collector will populate raw_messages and granola_notes
        initial_state = {
            "raw_messages": [],
            "granola_notes": [],
            "extracted_entities": [],
            "classified_contacts": [],
            "enrichment_results": [],
            "recommendations": [],
            "processing_errors": [],
            "scores": {},
            "graph_analysis": {},
            "contacts_needing_enrichment": [],
            "contacts_needing_classification": [],
            "batch_metadata": {
                "batch_run_id": thread_id,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "last_sync": None,  # Collector uses DEFAULT_LOOKBACK_HOURS
            },
        }

        result = await graph.ainvoke(
            initial_state,
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "db_session": db,  # Injected into Collector and Persister nodes
                }
            },
        )

        # Update batch run with results
        batch_meta = result.get("batch_metadata", {})
        errors = result.get("processing_errors", [])

        batch_run.status = "completed" if not errors else "completed_with_errors"
        batch_run.completed_at = datetime.now(timezone.utc)
        batch_run.messages_processed = batch_meta.get("message_count", 0)
        batch_run.contacts_updated = batch_meta.get("contacts_upserted", 0)
        batch_run.errors = errors
        await db.commit()

        return {
            "batch_id": thread_id,
            "status": batch_run.status,
            "messages_processed": batch_run.messages_processed,
            "contacts_updated": batch_run.contacts_updated,
            "errors": errors[:5] if errors else [],  # Cap error list for response
        }

    except Exception as exc:
        batch_run.status = "failed"
        batch_run.completed_at = datetime.now(timezone.utc)
        batch_run.errors = [str(exc)]
        await db.commit()
        raise HTTPException(status_code=500, detail=f"Batch run failed: {exc}") from exc


@router.get("/batch/status")
async def batch_status(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Get status of the most recent batch run."""
    result = await db.execute(
        select(BatchRun).order_by(BatchRun.started_at.desc()).limit(1)
    )
    run = result.scalar_one_or_none()
    if not run:
        return {"status": "no_runs", "last_run": None}

    return {
        "status": run.status,
        "last_run": {
            "id": str(run.id),
            "started_at": run.started_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "messages_processed": run.messages_processed,
            "contacts_updated": run.contacts_updated,
            "recommendations_gen": run.recommendations_gen,
        },
    }


@router.get("/batch/history")
async def batch_history(
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Get recent batch run history."""
    result = await db.execute(
        select(BatchRun).order_by(BatchRun.started_at.desc()).limit(limit)
    )
    runs = result.scalars().all()
    return [
        {
            "id": str(r.id),
            "started_at": r.started_at.isoformat(),
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "status": r.status,
            "messages_processed": r.messages_processed,
            "contacts_updated": r.contacts_updated,
            "error_count": len(r.errors) if r.errors else 0,
        }
        for r in runs
    ]
