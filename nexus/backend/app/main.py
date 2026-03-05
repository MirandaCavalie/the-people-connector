from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.config import get_settings
from app.database import async_session_factory, engine

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[type-arg]
    """Startup and shutdown lifecycle."""
    # Startup: verify DB connection and register pgvector
    async with async_session_factory() as session:
        await session.execute(text("SELECT 1"))
    app.state.graph = None  # LangGraph graph initialized in graph.py on first use
    yield
    # Shutdown: dispose engine
    await engine.dispose()


app = FastAPI(
    title="Nexus API",
    description="AI-powered networking CRM — Nexus backend",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Routers (imported here to avoid circular imports) ---
from app.api import batch, meetings  # noqa: E402

app.include_router(batch.router, prefix="/api")
app.include_router(meetings.router, prefix="/api")


@app.get("/health")
async def health() -> dict[str, Any]:
    """Health check — verifies DB connectivity."""
    try:
        async with async_session_factory() as session:
            await session.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception as exc:
        db_status = f"error: {exc}"

    return {"status": "ok", "db": db_status, "version": app.version}
