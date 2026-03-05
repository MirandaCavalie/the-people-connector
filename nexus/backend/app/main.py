from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text

from app.config import get_settings
from app.database import async_session_factory, engine

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[type-arg]
    """Startup and shutdown lifecycle."""
    # 1. Verify DB connectivity
    async with async_session_factory() as session:
        await session.execute(text("SELECT 1"))

    # 2. Initialize LangGraph PostgresSaver (uses psycopg3, NOT asyncpg)
    #    LANGGRAPH_DB_URL must be postgresql:// (no +asyncpg prefix)
    pool = AsyncConnectionPool(
        conninfo=settings.langgraph_db_url,
        max_size=5,
        open=False,
    )
    await pool.open()

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()  # Creates LangGraph checkpoint tables if not exist

    # 3. Build and compile LangGraph graph
    from app.agents.graph import build_nexus_graph
    app.state.graph = build_nexus_graph(checkpointer)
    app.state.db_pool = pool

    yield

    # Shutdown
    await pool.close()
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

# Routers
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

    graph_status = "ready" if getattr(app.state, "graph", None) else "not initialized"

    return {
        "status": "ok",
        "db": db_status,
        "graph": graph_status,
        "version": app.version,
    }
