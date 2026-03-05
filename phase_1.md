# Phase 1 — Foundation: Execution Plan

## Pre-flight

Before starting, review `docs/architecture.md` for full context on database schema, LangGraph graph design, and scoring profiles. If anything in the architecture seems wrong or could be improved, note it and suggest changes before implementing.

## Step 1: Project scaffold + Docker

Create the project structure as defined in `CLAUDE.md`. Set up:

- `docker-compose.yml` with `pgvector/pgvector:pg16` (port 5432) and backend service
- `backend/pyproject.toml` with dependencies:
  - `fastapi`, `uvicorn[standard]`, `pydantic-settings`
  - `sqlalchemy[asyncio]`, `asyncpg`, `alembic`
  - `pgvector` (SQLAlchemy integration)
  - `langgraph`, `langchain-anthropic`, `langchain-core`
  - `psycopg[binary]`, `psycopg-pool` (for LangGraph PostgresSaver)
  - `sentence-transformers` (for local embeddings)
  - `slack-sdk`, `python-telegram-bot`
  - `httpx` (for async HTTP in connectors)
  - `pytest`, `pytest-asyncio`
- `.env.example` with all required env vars
- `Makefile` with common commands (dev, migrate, test, batch)

Verify: `docker compose up -d` starts PostgreSQL with pgvector enabled.

## Step 2: Database + Models

Create SQLAlchemy async models for all Phase 1 tables:

- `contacts` — with `vector(384)` embedding column, `contact_type`, `signals` JSONB, `score_breakdown` JSONB
- `messages` — with dedup index on `(channel, channel_msg_id)`, `vector(384)` embedding
- `conversations` — grouped messages with summary
- `meeting_notes` — Granola-specific with `granola_id` unique, `action_items` JSONB
- `organizations` — with `vector(384)` embedding
- `contact_relationships` — edges with `relationship_type`, `strength`, unique constraint on `(contact_a_id, contact_b_id)`
- `recommendations` — with `status`, `priority`, `contact_ids` array
- `batch_runs` — tracking table with `langgraph_thread_id`

Set up Alembic with async support. Create initial migration.

Verify: `alembic upgrade head` creates all tables. Check with `\dt` in psql.

## Step 3: FastAPI scaffold

- `app/config.py` — pydantic-settings `Settings` class reading from `.env`
- `app/database.py` — async engine, `async_sessionmaker`, pgvector registration
- `app/main.py` — FastAPI app with lifespan (create engine on startup, dispose on shutdown)
- Health endpoint: `GET /health` returns `{"status": "ok", "db": "connected"}`
- Include CORS middleware (allow localhost:5173 for future frontend)

Verify: `curl http://localhost:8000/health` returns 200.

## Step 4: Connectors

All connectors implement a common interface:

```python
class BaseConnector(ABC):
    @abstractmethod
    async def fetch_messages(self, since: datetime) -> list[NormalizedMessage]

@dataclass
class NormalizedMessage:
    channel: str            # "slack", "telegram", "granola"
    channel_msg_id: str     # For dedup
    sender_name: str
    sender_id: str          # Channel-specific ID
    content: str
    sent_at: datetime
    metadata: dict          # Channel-specific extras
```

### Slack connector
- Use `slack_sdk.web.async_client.AsyncWebClient`
- Fetch with `conversations_history(channel=..., oldest=since_timestamp)`
- Resolve user IDs to names via `users_info` (cache results)
- Handle pagination (`has_more` + `cursor`)

### Telegram connector
- Use `python-telegram-bot` or direct HTTP to Bot API
- Fetch with `getUpdates(offset=last_update_id+1)`
- Store `last_update_id` in `batch_runs` metadata or a simple key-value table
- Extract text from regular messages and captions from media

### Granola webhook
- `POST /api/meetings/webhook` endpoint
- Accept JSON payload from Zapier with fields: `title`, `participants`, `summary`, `action_items`, `transcript_highlights`, `date`
- Store in `meeting_notes` table
- Queue for next batch processing (or process inline if batch is not running)
- Handle missing fields gracefully — Granola/Zapier payloads can vary

Verify: Write integration tests with mock data for each connector.

## Step 5: LangGraph — Collector node

Orchestrates all connectors:

```python
async def collector_node(state: NexusState) -> dict:
    slack = SlackConnector(settings)
    telegram = TelegramConnector(settings)
    
    messages = []
    messages += await slack.fetch_messages(since=last_sync_time)
    messages += await telegram.fetch_messages(since=last_sync_time)
    granola_notes = await fetch_pending_granola_notes()
    
    return {
        "raw_messages": deduplicate(messages),
        "granola_notes": granola_notes,
        "batch_metadata": {"message_count": len(messages), ...}
    }
```

## Step 6: LangGraph — Extractor node

Uses Claude structured output to extract from messages:

- **Entities**: person names, organizations, products mentioned
- **Sentiment**: per-message float -1 to 1
- **Topics**: list of topic tags
- **Intent**: question, update, request, intro, casual
- **Key quotes**: notable statements

Use `ChatAnthropic` from `langchain-anthropic`. For structured output, use Claude's native JSON mode by asking for JSON in the system prompt and parsing the response. Alternatively use LangChain's `.with_structured_output()` if compatible.

Process messages in batches of ~20 for token efficiency.

## Step 7: LangGraph — Classifier node

Uses Claude to classify each contact:

- **Primary type**: investor, founder, operator, connector, mentor_seeker, unknown
- **Secondary types**: list (people can be multiple types)
- **Value signals**: type-specific signals detected from conversation context
- **Confidence**: 0-1

The system prompt should include examples of what each type looks like in conversation patterns. See `docs/architecture.md` §5 for the full scoring profiles and signal lists.

## Step 8: Wire the graph

Build the initial LangGraph `StateGraph` with:

```python
builder = StateGraph(NexusState)
builder.add_node("collector", collector_node)
builder.add_node("extractor", extractor_node)  
builder.add_node("classifier", classifier_node)
builder.add_node("persister", persister_node)  # Simple version: just save to DB

builder.add_edge(START, "collector")
builder.add_edge("collector", "extractor")
builder.add_edge("extractor", "classifier")
builder.add_edge("classifier", "persister")
builder.add_edge("persister", END)

# PostgresSaver for checkpointing
pool = ConnectionPool(conninfo=settings.database_url_sync)
checkpointer = PostgresSaver(pool)
checkpointer.setup()

graph = builder.compile(checkpointer=checkpointer)
```

Note: Phase 1 graph is linear (no conditional edges yet). The Router → Enricher branch comes in Phase 2.

## Step 9: Batch endpoint

```python
@router.post("/api/batch/run")
async def trigger_batch(db: AsyncSession = Depends(get_db)):
    batch_run = BatchRun(status="running")
    db.add(batch_run)
    await db.commit()
    
    result = await graph.ainvoke(
        {"raw_messages": [], "granola_notes": [], ...},
        config={"configurable": {"thread_id": str(batch_run.id)}}
    )
    
    batch_run.status = "completed"
    batch_run.completed_at = datetime.utcnow()
    await db.commit()
    
    return {"batch_id": str(batch_run.id), "status": "completed"}
```

## Step 10: Tests

- Unit tests for each connector with mocked API responses
- Unit test for extractor node with sample messages → verify entity extraction
- Unit test for classifier node with sample contacts → verify type classification
- Integration test: full graph execution with mock data end-to-end
- Test database operations: upsert contacts, dedup messages

## Definition of done (Phase 1)

- [ ] `docker compose up` starts PostgreSQL with pgvector
- [ ] All tables created via Alembic migration
- [ ] FastAPI health endpoint returns 200
- [ ] Slack connector fetches and normalizes messages
- [ ] Telegram connector fetches and normalizes messages
- [ ] Granola webhook receives and stores meeting notes
- [ ] LangGraph graph executes: Collector → Extractor → Classifier → Persister
- [ ] Contacts are created/updated in PostgreSQL with type and signals
- [ ] Messages are stored with dedup working
- [ ] `POST /api/batch/run` triggers full pipeline
- [ ] Tests pass