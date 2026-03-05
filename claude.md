# NEXUS — AI Networking CRM

## What is this

Nexus is a personal networking CRM powered by AI agents. It ingests conversations from **Granola** (meeting notes), **Slack**, and **Telegram**, builds a relationship graph, classifies contacts by type and contextual value, and generates actionable recommendations for follow-ups and introductions.

Built for VCs, connectors, and operators who live in conversations.

## Stack

- **Agent orchestration**: LangGraph (StateGraph, conditional edges, PostgresSaver checkpointer)
- **LLM**: Claude API via `langchain-anthropic` (`ChatAnthropic`, model `claude-sonnet-4-5-20250929`)
- **Embeddings**: Local open-source via `sentence-transformers` (`all-MiniLM-L6-v2`, 384 dims) — no OpenAI dependency
- **Backend**: FastAPI (async)
- **Database**: PostgreSQL 16 + pgvector extension
- **ORM**: SQLAlchemy 2.0 async + Alembic migrations
- **Web search/enrichment**: Tavily API
- **Connectors**: `slack-sdk`, `python-telegram-bot`, Granola via Zapier webhook
- **Frontend**: React + Vite + Tailwind (Phase 4, not yet)
- **Containers**: Docker Compose for local dev

## Project structure

```
nexus/
├── docker-compose.yml
├── .env.example
├── Makefile
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/versions/
│   ├── app/
│   │   ├── main.py              # FastAPI app + lifespan
│   │   ├── config.py            # pydantic-settings, reads .env
│   │   ├── database.py          # async engine, session factory, pgvector
│   │   ├── models/              # SQLAlchemy models
│   │   ├── schemas/             # Pydantic request/response
│   │   ├── api/                 # FastAPI routers
│   │   ├── connectors/          # Slack, Telegram, Granola
│   │   ├── agents/              # LangGraph graph, nodes, state, prompts
│   │   │   ├── graph.py         # build_nexus_graph()
│   │   │   ├── state.py         # NexusState TypedDict
│   │   │   ├── prompts.py       # All LLM system prompts
│   │   │   └── nodes/           # One file per node
│   │   └── services/            # Embedding, search, batch scheduler
│   └── tests/
└── frontend/                    # Phase 4, not yet
```

## Key commands

```bash
# Start all services
docker compose up -d

# Run migrations
cd backend && alembic upgrade head

# Run the API server (dev)
cd backend && uvicorn app.main:app --reload --port 8000

# Trigger a batch run manually
curl -X POST http://localhost:8000/api/batch/run

# Run tests
cd backend && pytest

# Type check
cd backend && mypy app/
```

## Architecture overview

Read `docs/architecture.md` for the full design document with database schema, LangGraph graph definition, scoring profiles, and API endpoints.

### LangGraph pipeline (batch, every 6h)

```
START → Collector → Extractor → Classifier → [Router] → Enricher OR Skip → Scorer → Graph Analyzer → Recommender → Persister → END
```

- **Collector**: Fetches new messages from Slack (`conversations.history`), Telegram (`getUpdates`), and Granola webhook queue
- **Extractor**: Claude structured output → entities, sentiment, topics, intent
- **Classifier**: Claude → contact type (investor/founder/connector/operator/mentor_seeker) + value signals
- **Router**: Conditional edge — routes to Enricher if contact is new or stale, otherwise skips
- **Enricher**: Tavily search for person + org, generates bio summary
- **Scorer**: Python formulas with type-specific weight profiles (see `docs/architecture.md` §5)
- **Graph Analyzer**: Detects relationship clusters, bridge contacts, intro opportunities
- **Recommender**: Claude with full context → follow-ups, connections, re-engagement actions
- **Persister**: Writes everything to PostgreSQL

### Contact scoring — different types have different weights

An investor is scored heavily on capital_signals (0.30) and network_value (0.25). A founder is scored on potential_signals (0.25) and depth (0.15). A connector is scored on intro_quality (0.35). See `agents/scoring/profiles.py` for all profiles.

### Granola integration

Granola has no public API. Integration path: Granola → Zapier trigger ("New Meeting Note") → POST webhook to `/api/meetings/webhook`. The webhook receives JSON with title, participants, summary, action_items, and transcript_highlights. Backup path: Granola posts to a dedicated Slack channel, Nexus reads it via the Slack connector.

## Database

PostgreSQL 16 with pgvector. Key tables: `contacts`, `messages`, `conversations`, `meeting_notes`, `organizations`, `contact_relationships`, `recommendations`, `batch_runs`. Embeddings use 384 dimensions (sentence-transformers). Full schema in `docs/architecture.md` §6.

## Current phase: Phase 1 — Foundation

### What to build (in order)

1. **Docker Compose** with pgvector/pgvector:pg16 + backend service
2. **SQLAlchemy models** for all tables + Alembic initial migration
3. **FastAPI scaffold** with config, database setup, health endpoint
4. **Slack connector** — fetch `conversations.history` since last sync, normalize to common message format
5. **Telegram connector** — fetch `getUpdates` with offset, normalize to same format
6. **Granola webhook** — POST `/api/meetings/webhook` endpoint that receives Zapier payloads
7. **LangGraph nodes**: Collector + Extractor + Classifier (these 3 first)
8. **LangGraph graph**: Wire nodes with edges, compile with PostgresSaver
9. **Batch endpoint**: `POST /api/batch/run` triggers the graph
10. **Basic tests** for connectors and graph execution

### What NOT to build yet

- Frontend (Phase 4)
- Enricher node with Tavily (Phase 2)
- Recommender node (Phase 3)
- Graph Analyzer (Phase 3)
- WhatsApp connector (Phase 5)

## Code conventions

- Python 3.12+
- Use `async/await` everywhere — async SQLAlchemy, async FastAPI, async LangGraph nodes
- Type hints on all functions
- Pydantic v2 for all schemas
- Use `response_format` with JSON schema for Claude structured outputs (not `json_mode`)
- LangGraph state uses `TypedDict` with `Annotated` reducers where accumulation is needed
- One file per SQLAlchemy model, one file per LangGraph node
- Environment variables via pydantic-settings, never hardcode secrets
- Use `uv` as package manager if available, otherwise `pip`

## Environment variables needed (.env)

```
DATABASE_URL=postgresql+asyncpg://nexus:nexus@localhost:5432/nexus
ANTHROPIC_API_KEY=sk-ant-...
TAVILY_API_KEY=tvly-...          # Phase 2
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNELS=C01XXXX,C02XXXX
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_IDS=123456,789012
BATCH_INTERVAL_HOURS=6
```

## Important gotchas

- pgvector dimension must match embedding model: `sentence-transformers/all-MiniLM-L6-v2` outputs 384 dims, NOT 1536
- LangGraph's `PostgresSaver` needs `psycopg` (v3), not `psycopg2`. Use `psycopg[binary]` and `psycopg_pool`
- Call `checkpointer.setup()` before first graph run to create checkpoint tables
- Granola webhook payloads vary — always handle missing fields gracefully
- Slack API returns messages newest-first; reverse before processing
- Telegram `getUpdates` requires storing the last `update_id` offset between batches