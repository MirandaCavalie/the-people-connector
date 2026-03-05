"""Batch run API — placeholder, wired in Step 9."""

from fastapi import APIRouter

router = APIRouter(tags=["batch"])


@router.get("/batch/status")
async def batch_status() -> dict[str, str]:
    return {"status": "idle"}
