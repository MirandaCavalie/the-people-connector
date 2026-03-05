# NEXUS v3 — Networking CRM con LangGraph

## Arquitectura Completa para Producto

---

## 1. Visión del Producto

Nexus es un CRM de networking AI-first diseñado para VCs, conectores, y operadores que viven en conversaciones. Ingesta datos de **Granola** (meeting notes), **Slack**, y **Telegram**, construye un grafo de relaciones, clasifica contactos por tipo y valor contextual, y genera recomendaciones accionables de follow-up y conexiones.

### Principio central
> Las conversaciones son el ground truth. Todo lo demás (enrichment, scoring, recomendaciones) se construye sobre lo que realmente se dijo.

---

## 2. Fuentes de Datos (Inputs)

### Granola (Meeting Notes)
Granola no expone una API pública directa, pero ofrece varias vías de integración:

- **Zapier Integration**: Trigger "New Meeting Note" → webhook a Nexus. Granola envía el resumen estructurado, action items, participantes, y transcript highlights. Este es el path principal.
- **Slack Integration**: Granola puede postear resúmenes a un canal de Slack dedicado (#granola-notes). Nexus monitorea ese canal y parsea los resúmenes.
- **Notion Export**: Como fallback, Granola exporta a Notion. Se puede usar la Notion API para leer las notas.
- **Manual Export**: Granola permite copiar notas con formato. Se puede pegar directamente en Nexus como input manual.

**Recomendación**: Usar Zapier webhook como input principal + Slack channel como backup. El webhook de Zapier envía JSON estructurado con: título del meeting, participantes, resumen, action items, transcript highlights, y fecha.

### Slack
- **slack-sdk** (Python) con Bot Token
- `conversations.history()` para fetch de mensajes por canal
- `conversations.list()` para descubrir canales
- `users.info()` para resolver IDs a nombres
- Socket Mode disponible para real-time si se necesita después

### Telegram
- **python-telegram-bot** con Bot Token
- `getUpdates()` con offset para batch polling
- Soporta grupos y conversaciones 1:1
- Acceso a mensajes, media captions, forwards

### WhatsApp (Fase 2)
- **WhatsApp Business API** (requiere verificación de Meta)
- Alternativa: **baileys** (Node.js, protocolo web) — requiere un microservicio Node
- Alternativa: **whatsapp-web.js** — más frágil pero funcional

---

## 3. Stack Tecnológico

| Capa | Tecnología | Por qué |
|------|-----------|---------|
| **Orquestación de Agentes** | LangGraph | Grafos stateful con checkpoints, conditional edges, subgraphs |
| **LLM Principal** | Claude Sonnet 4.5 vía `langchain-anthropic` | Structured output, análisis de conversaciones largo, zero OpenAI dependency |
| **Búsqueda Web** | Tavily | API diseñada para agentes, resultados limpios |
| **Backend API** | FastAPI | Async, tipado, OpenAPI docs automáticas |
| **Base de Datos** | PostgreSQL 16 + pgvector | Relacional + embeddings + checkpointer de LangGraph nativo |
| **ORM** | SQLAlchemy 2.0 (async) | Migraciones con Alembic |
| **Embeddings** | `sentence-transformers/all-MiniLM-L6-v2` (local) | 384 dims, gratis, sin API calls, sin rate limits |
| **Frontend** | React + Vite + Tailwind | Dashboard profesional |
| **Estado Frontend** | Zustand | Ligero, sin boilerplate |
| **Scheduler** | APScheduler | Batch jobs in-process, configurable |
| **Checkpointer** | PostgresSaver (LangGraph) | Persistencia de estado del grafo en PostgreSQL, usa `psycopg` v3 |
| **Observabilidad** | LangSmith | Tracing de agentes, debug visual |
| **Containers** | Docker Compose | PostgreSQL + API + Frontend local |

### Por qué PostgreSQL desde el día 1 (cambio vs v2)
Al usar LangGraph con checkpointing, necesitas un backend de persistencia. LangGraph ofrece `PostgresSaver` nativo que guarda el estado del grafo en PostgreSQL. Usar SQLite + ChromaDB significaría tener 3 sistemas de storage (SQLite para datos, ChromaDB para embeddings, y un checkpointer separado para LangGraph). PostgreSQL con pgvector unifica todo: datos relacionales, embeddings, y checkpoints de LangGraph en un solo sistema. Docker Compose lo hace zero-config.

---

## 4. Arquitectura LangGraph

### 4.1 Estado del Grafo Principal

```python
from typing import TypedDict, Annotated, Literal
from langgraph.graph import add_messages
import operator

class ContactProfile(TypedDict):
    id: str
    name: str
    org: str
    role: str
    contact_type: Literal[
        "investor", "founder", "operator", 
        "mentor", "connector", "mentor_seeker", "unknown"
    ]
    channels: list[str]
    signals: dict          # Detected value signals
    enrichment: dict       # Tavily/web results
    score: float
    trend: str

class NexusState(TypedDict):
    # Input
    raw_messages: list[dict]           # Batch of new messages from all channels
    granola_notes: list[dict]          # Meeting notes from Granola
    
    # Processing pipeline (accumulated across nodes)
    extracted_entities: Annotated[list[dict], operator.add]
    classified_contacts: Annotated[list[ContactProfile], operator.add]
    enrichment_results: Annotated[list[dict], operator.add]
    
    # Analysis outputs
    scores: dict                       # contact_id -> score
    graph_analysis: dict               # Relationship graph metrics
    recommendations: Annotated[list[dict], operator.add]
    
    # Control flow
    contacts_needing_enrichment: list[str]   # IDs to enrich
    contacts_needing_classification: list[str]
    processing_errors: Annotated[list[str], operator.add]
    batch_metadata: dict               # Timestamp, counts, stats
```

### 4.2 Grafo Principal con Subgraphs

```
                    START
                      │
                      ▼
               ┌─────────────┐
               │  COLLECTOR   │  Fetch from Slack, Telegram, Granola webhook
               │  (parallel)  │  Deduplicate, normalize format
               └──────┬──────┘
                      │
                      ▼
               ┌─────────────┐
               │  EXTRACTOR   │  GPT-4o structured output
               │              │  → entities, sentiment, topics, intent
               └──────┬──────┘
                      │
                      ▼
               ┌─────────────┐
               │ CLASSIFIER   │  GPT-4o: detect contact type + signals
               │              │  → investor/founder/connector/etc
               │              │  → value signals per type
               └──────┬──────┘
                      │
                      ▼
              ┌───────────────┐
              │  ROUTER       │  Conditional edge
              │               │  ¿Needs enrichment?
              └───┬───────┬───┘
                  │       │
            ┌─────┘       └─────┐
            ▼                   ▼
    ┌───────────────┐   ┌──────────────┐
    │  ENRICHER     │   │  SKIP        │
    │  (subgraph)   │   │  ENRICHMENT  │
    │               │   │              │
    │  ┌─────────┐  │   └──────┬───────┘
    │  │ Tavily  │  │          │
    │  │ Search  │  │          │
    │  └────┬────┘  │          │
    │       ▼       │          │
    │  ┌─────────┐  │          │
    │  │LinkedIn │  │          │
    │  │ Scrape  │  │          │
    │  └────┬────┘  │          │
    │       ▼       │          │
    │  ┌─────────┐  │          │
    │  │Summarize│  │          │
    │  │  Bio    │  │          │
    │  └─────────┘  │          │
    └───────┬───────┘          │
            │                  │
            └────────┬─────────┘
                     ▼
              ┌─────────────┐
              │   SCORER     │  Profile-weighted scoring
              │              │  → relationship_score per contact
              │              │  → trend detection
              └──────┬──────┘
                     │
                     ▼
              ┌─────────────┐
              │   GRAPH      │  Analyze contact relationships
              │   ANALYZER   │  → clusters, bridges, structural holes
              │              │  → connection opportunities
              └──────┬──────┘
                     │
                     ▼
              ┌─────────────┐
              │ RECOMMENDER  │  GPT-4o with full context
              │              │  → follow-ups, intros, re-engage
              │              │  → prioritized action list
              └──────┬──────┘
                     │
                     ▼
              ┌─────────────┐
              │  PERSISTER   │  Write all results to PostgreSQL
              │              │  → upsert contacts, messages
              │              │  → update scores, embeddings
              │              │  → insert recommendations
              └──────┬──────┘
                     │
                     ▼
                    END
```

### 4.3 Implementación del Grafo

```python
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

# --- Node functions ---

async def collector_node(state: NexusState) -> dict:
    """Fetch new messages from all channels since last batch."""
    messages = []
    messages += await fetch_slack_messages(state["batch_metadata"]["last_sync"])
    messages += await fetch_telegram_messages(state["batch_metadata"]["last_sync"])
    granola = await fetch_granola_webhook_queue()
    
    return {
        "raw_messages": deduplicate(messages),
        "granola_notes": granola,
        "batch_metadata": {
            **state["batch_metadata"],
            "message_count": len(messages),
            "granola_count": len(granola)
        }
    }

async def extractor_node(state: NexusState) -> dict:
    """Extract entities, sentiment, topics from messages using structured output."""
    all_messages = state["raw_messages"] + normalize_granola(state["granola_notes"])
    
    # Process in batches of 20 messages for token efficiency
    entities = []
    for batch in chunk(all_messages, 20):
        result = await anthropic_client.messages.create(
            model="claude-sonnet-4-5-20250929",
            max_tokens=4096,
            messages=[
                {"role": "user", "content": json.dumps(batch)}
            ],
            system=EXTRACTOR_PROMPT,
        )
        entities.extend(json.loads(result.choices[0].message.content)["entities"])
    
    return {"extracted_entities": entities}

async def classifier_node(state: NexusState) -> dict:
    """Classify contacts by type and detect value signals."""
    contacts_to_classify = get_new_or_changed_contacts(state["extracted_entities"])
    
    classified = []
    for contact in contacts_to_classify:
        result = await anthropic_client.messages.create(
            model="claude-sonnet-4-5-20250929",
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": CLASSIFIER_PROMPT},
                {"role": "user", "content": json.dumps({
                    "contact": contact,
                    "recent_messages": get_messages_for(contact, state["raw_messages"]),
                    "granola_mentions": get_granola_mentions(contact, state["granola_notes"])
                })}
            ]
        )
        classification = json.loads(result.choices[0].message.content)
        classified.append(ContactProfile(
            id=contact["id"],
            name=contact["name"],
            org=classification.get("org", ""),
            role=classification.get("role", ""),
            contact_type=classification["primary_type"],
            channels=contact.get("channels", []),
            signals=classification["signals"],
            enrichment={},
            score=0,
            trend="unknown"
        ))
    
    return {
        "classified_contacts": classified,
        "contacts_needing_enrichment": [
            c["id"] for c in classified 
            if should_enrich(c)  # New contacts or stale enrichment
        ]
    }

def enrichment_router(state: NexusState) -> str:
    """Conditional edge: route to enricher or skip."""
    if state.get("contacts_needing_enrichment"):
        return "enricher"
    return "skip_enrichment"

async def enricher_node(state: NexusState) -> dict:
    """Enrich contacts via Tavily search and web scraping."""
    results = []
    for contact_id in state["contacts_needing_enrichment"]:
        contact = find_contact(contact_id, state["classified_contacts"])
        
        # Tavily search: person + org
        search_result = await tavily.search(
            query=f"{contact['name']} {contact['org']}",
            search_depth="advanced",
            max_results=5,
            include_domains=["linkedin.com", "crunchbase.com", "twitter.com"]
        )
        
        # Tavily search: org/startup
        if contact["org"]:
            org_result = await tavily.search(
                query=f"{contact['org']} startup company",
                search_depth="advanced",
                max_results=3
            )
        else:
            org_result = {"results": []}
        
        # Generate bio summary with LLM
        bio = await generate_bio_summary(contact, search_result, org_result)
        
        results.append({
            "contact_id": contact_id,
            "tavily_person": search_result,
            "tavily_org": org_result,
            "bio": bio,
            "linkedin_url": extract_linkedin(search_result),
            "crunchbase_url": extract_crunchbase(search_result),
            "recent_news": extract_news(search_result),
            "enriched_at": datetime.utcnow().isoformat()
        })
    
    return {"enrichment_results": results}

async def skip_enrichment_node(state: NexusState) -> dict:
    """No-op node when enrichment is not needed."""
    return {}

async def scorer_node(state: NexusState) -> dict:
    """Score contacts using profile-weighted formulas."""
    scores = {}
    for contact in state["classified_contacts"]:
        profile = SCORING_PROFILES[contact["contact_type"]]
        scores[contact["id"]] = compute_weighted_score(
            contact=contact,
            profile=profile,
            messages=state["raw_messages"],
            enrichment=find_enrichment(contact["id"], state["enrichment_results"])
        )
    return {"scores": scores}

async def graph_analyzer_node(state: NexusState) -> dict:
    """Analyze the relationship graph between contacts."""
    # Build adjacency from co-mentions in conversations and Granola notes
    edges = detect_relationships(
        state["extracted_entities"],
        state["granola_notes"],
        state["classified_contacts"]
    )
    
    analysis = {
        "clusters": detect_clusters(edges),          # Groups by topic/sector
        "bridges": find_bridge_contacts(edges),       # Connectors between clusters
        "structural_holes": find_structural_holes(edges),  # Missing connections
        "connection_opportunities": find_intro_opportunities(
            edges, state["classified_contacts"], state["scores"]
        )
    }
    return {"graph_analysis": analysis}

async def recommender_node(state: NexusState) -> dict:
    """Generate actionable recommendations using full context."""
    context = {
        "contacts": state["classified_contacts"],
        "scores": state["scores"],
        "graph": state["graph_analysis"],
        "recent_messages": summarize_recent_messages(state["raw_messages"]),
        "granola_insights": summarize_granola(state["granola_notes"])
    }
    
    result = await anthropic_client.messages.create(
        model="claude-sonnet-4-5-20250929",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": RECOMMENDER_PROMPT},
            {"role": "user", "content": json.dumps(context)}
        ]
    )
    
    recommendations = json.loads(result.choices[0].message.content)
    return {"recommendations": recommendations["actions"]}

async def persister_node(state: NexusState) -> dict:
    """Write all results to PostgreSQL."""
    async with get_db_session() as session:
        await upsert_contacts(session, state["classified_contacts"], state["enrichment_results"])
        await insert_messages(session, state["raw_messages"])
        await update_scores(session, state["scores"])
        await upsert_relationships(session, state["graph_analysis"])
        await insert_recommendations(session, state["recommendations"])
        await update_embeddings(session, state["classified_contacts"])
        await session.commit()
    
    return {"batch_metadata": {
        **state["batch_metadata"],
        "completed_at": datetime.utcnow().isoformat()
    }}


# --- Build the graph ---

def build_nexus_graph(db_pool: ConnectionPool):
    builder = StateGraph(NexusState)
    
    # Add nodes
    builder.add_node("collector", collector_node)
    builder.add_node("extractor", extractor_node)
    builder.add_node("classifier", classifier_node)
    builder.add_node("enricher", enricher_node)
    builder.add_node("skip_enrichment", skip_enrichment_node)
    builder.add_node("scorer", scorer_node)
    builder.add_node("graph_analyzer", graph_analyzer_node)
    builder.add_node("recommender", recommender_node)
    builder.add_node("persister", persister_node)
    
    # Linear edges
    builder.add_edge(START, "collector")
    builder.add_edge("collector", "extractor")
    builder.add_edge("extractor", "classifier")
    
    # Conditional edge: enrich or skip
    builder.add_conditional_edges(
        "classifier",
        enrichment_router,
        {
            "enricher": "enricher",
            "skip_enrichment": "skip_enrichment"
        }
    )
    
    # Both paths converge at scorer
    builder.add_edge("enricher", "scorer")
    builder.add_edge("skip_enrichment", "scorer")
    
    # Continue pipeline
    builder.add_edge("scorer", "graph_analyzer")
    builder.add_edge("graph_analyzer", "recommender")
    builder.add_edge("recommender", "persister")
    builder.add_edge("persister", END)
    
    # Compile with PostgreSQL checkpointer
    checkpointer = PostgresSaver(db_pool)
    checkpointer.setup()  # Creates checkpoint tables
    
    graph = builder.compile(checkpointer=checkpointer)
    return graph
```

### 4.4 Enricher como Subgraph (para lógica compleja interna)

```python
class EnricherSubState(TypedDict):
    contact: ContactProfile
    tavily_results: dict
    linkedin_data: dict
    news_articles: list[dict]
    generated_bio: str
    enrichment_complete: bool

def build_enricher_subgraph():
    builder = StateGraph(EnricherSubState)
    
    builder.add_node("tavily_search", tavily_search_node)
    builder.add_node("linkedin_extract", linkedin_extract_node)
    builder.add_node("news_search", news_search_node)
    builder.add_node("bio_generator", bio_generator_node)
    
    builder.add_edge(START, "tavily_search")
    
    # Tavily and LinkedIn can run conceptually in sequence
    builder.add_edge("tavily_search", "linkedin_extract")
    builder.add_edge("linkedin_extract", "news_search")
    builder.add_edge("news_search", "bio_generator")
    builder.add_edge("bio_generator", END)
    
    return builder.compile()
```

---

## 5. Scoring por Tipo de Contacto

### Perfiles de scoring

```python
SCORING_PROFILES = {
    "investor": {
        "weights": {
            "recency": 0.15,      # Less important — investors are busy
            "frequency": 0.10,
            "sentiment": 0.10,
            "depth": 0.10,
            "capital_signals": 0.30,   # Fund size, dry powder, recent deploys
            "network_value": 0.25,     # LP network, co-invest relationships
        },
        "value_signals": [
            "fund_size", "recent_investments", "board_seats",
            "lp_relationships", "sector_focus_match", "check_size",
            "decision_speed", "follow_on_tendency"
        ],
        "decay_rate": 0.02  # Slow decay — investor relationships are long-term
    },
    "founder": {
        "weights": {
            "recency": 0.15,
            "frequency": 0.15,
            "sentiment": 0.10,
            "depth": 0.15,
            "potential_signals": 0.25,  # Traction, team, market
            "coachability": 0.10,       # Responsiveness, follow-through
            "network_value": 0.10,
        },
        "value_signals": [
            "arr_mrr", "growth_rate", "fundraising_stage",
            "team_pedigree", "market_size", "product_milestones",
            "hiring_velocity", "customer_logos"
        ],
        "decay_rate": 0.05  # Faster decay — founders move fast
    },
    "connector": {
        "weights": {
            "recency": 0.15,
            "frequency": 0.20,
            "sentiment": 0.05,
            "depth": 0.05,
            "intro_quality": 0.35,     # Quality of past intros
            "network_breadth": 0.20,   # Diversity of connections
        },
        "value_signals": [
            "intro_frequency", "sectors_covered",
            "seniority_of_connections", "follow_through_rate",
            "response_speed", "intro_conversion_rate"
        ],
        "decay_rate": 0.03
    },
    "operator": {
        "weights": {
            "recency": 0.20,
            "frequency": 0.15,
            "sentiment": 0.15,
            "depth": 0.20,
            "expertise_signals": 0.20, # Domain knowledge depth
            "network_value": 0.10,
        },
        "value_signals": [
            "domain_expertise", "years_experience", "companies_scaled",
            "advisory_roles", "speaking_engagements", "content_output"
        ],
        "decay_rate": 0.03
    },
    "mentor_seeker": {
        "weights": {
            "recency": 0.10,
            "frequency": 0.10,
            "sentiment": 0.15,
            "depth": 0.20,
            "growth_potential": 0.30,  # Trajectory, learning speed
            "give_back_potential": 0.15,
        },
        "value_signals": [
            "questions_quality", "advice_implemented",
            "career_trajectory", "domain_potential",
            "reciprocity_signals", "ambition_level"
        ],
        "decay_rate": 0.04
    }
}

def compute_weighted_score(contact, profile, messages, enrichment):
    weights = profile["weights"]
    
    # Base metrics (calculated from messages)
    recency = exponential_decay(
        days_since_last_contact(contact),
        rate=profile["decay_rate"]
    )
    frequency = normalize(messages_per_month(contact, messages), max_val=30)
    sentiment = (avg_sentiment(contact, messages) + 1) / 2  # -1,1 → 0,1
    depth = normalize(avg_message_length(contact, messages), max_val=500)
    
    # Type-specific signals (from classifier + enrichment)
    type_scores = compute_type_signals(
        contact_type=contact["contact_type"],
        signals=contact["signals"],
        enrichment=enrichment,
        expected_signals=profile["value_signals"]
    )
    
    # Weighted sum
    base_score = (
        weights["recency"] * recency +
        weights["frequency"] * frequency +
        weights["sentiment"] * sentiment +
        weights["depth"] * depth
    )
    
    # Add type-specific weights
    for key, weight in weights.items():
        if key not in ["recency", "frequency", "sentiment", "depth"]:
            base_score += weight * type_scores.get(key, 0)
    
    return round(base_score * 100, 1)
```

---

## 6. Modelo de Datos (PostgreSQL)

```sql
-- Contacts with type-aware scoring
CREATE TABLE contacts (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                TEXT NOT NULL,
    email               TEXT,
    phone               TEXT,
    role                TEXT,
    organization_id     UUID REFERENCES organizations(id),
    
    -- AI Classification
    contact_type        TEXT NOT NULL DEFAULT 'unknown',
    contact_types       TEXT[] DEFAULT '{}',     -- Can have multiple types
    type_confidence     FLOAT DEFAULT 0,
    signals             JSONB DEFAULT '{}',
    
    -- Profile
    bio                 TEXT,
    avatar_url          TEXT,
    tags                TEXT[] DEFAULT '{}',
    topics              TEXT[] DEFAULT '{}',
    embedding           vector(384),       -- sentence-transformers/all-MiniLM-L6-v2
    
    -- Type-weighted scoring
    relationship_score  FLOAT DEFAULT 0,
    sentiment_avg       FLOAT DEFAULT 0,
    contact_frequency   INT DEFAULT 0,
    trend               TEXT DEFAULT 'stable',
    score_breakdown     JSONB DEFAULT '{}',  -- Detailed per-weight scores
    
    -- Enrichment
    linkedin_url        TEXT,
    twitter_url         TEXT,
    crunchbase_url      TEXT,
    enrichment_data     JSONB DEFAULT '{}',
    last_enriched       TIMESTAMPTZ,
    
    -- Source tracking
    source_channel      TEXT,
    first_contact       TIMESTAMPTZ DEFAULT NOW(),
    last_contact        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    updated_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_contacts_embedding ON contacts 
    USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
CREATE INDEX idx_contacts_type_score ON contacts(contact_type, relationship_score DESC);
CREATE INDEX idx_contacts_tags ON contacts USING gin(tags);

-- Organizations
CREATE TABLE organizations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                TEXT NOT NULL,
    sector              TEXT,
    stage               TEXT,
    description         TEXT,
    website             TEXT,
    enrichment_data     JSONB DEFAULT '{}',
    embedding           vector(384),
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    updated_at          TIMESTAMPTZ DEFAULT NOW()
);

-- Messages from all channels
CREATE TABLE messages (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id     UUID REFERENCES conversations(id),
    sender_id           UUID REFERENCES contacts(id),
    channel             TEXT NOT NULL,           -- slack, telegram, granola
    channel_msg_id      TEXT,
    content             TEXT NOT NULL,
    embedding           vector(384),
    
    -- AI extraction
    entities            JSONB DEFAULT '[]',
    sentiment           FLOAT,
    topics              TEXT[] DEFAULT '{}',
    intent              TEXT,
    
    sent_at             TIMESTAMPTZ NOT NULL,
    processed           BOOLEAN DEFAULT FALSE,
    created_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE UNIQUE INDEX idx_messages_dedup ON messages(channel, channel_msg_id);
CREATE INDEX idx_messages_unprocessed ON messages(processed) WHERE NOT processed;

-- Conversations (grouped messages)
CREATE TABLE conversations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    channel             TEXT NOT NULL,
    channel_id          TEXT NOT NULL,
    participants        UUID[] DEFAULT '{}',
    summary             TEXT,
    topic_tags          TEXT[] DEFAULT '{}',
    message_count       INT DEFAULT 0,
    first_message       TIMESTAMPTZ,
    last_message        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT NOW()
);

-- Granola meeting notes (dedicated table)
CREATE TABLE meeting_notes (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    granola_id          TEXT UNIQUE,            -- Dedup key from Granola
    title               TEXT,
    participants        UUID[] DEFAULT '{}',
    summary             TEXT,
    action_items        JSONB DEFAULT '[]',
    transcript_highlights JSONB DEFAULT '[]',
    topics              TEXT[] DEFAULT '{}',
    embedding           vector(384),
    meeting_date        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT NOW()
);

-- Relationship graph between contacts
CREATE TABLE contact_relationships (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    contact_a_id        UUID REFERENCES contacts(id) ON DELETE CASCADE,
    contact_b_id        UUID REFERENCES contacts(id) ON DELETE CASCADE,
    relationship_type   TEXT,    -- co_investor, portfolio, mentor_mentee,
                                -- introduced_by, co_mentioned, same_deal
    strength            FLOAT DEFAULT 0,
    detected_via        TEXT,    -- conversation, granola, enrichment, manual
    context             TEXT,
    last_interaction    TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    
    UNIQUE(contact_a_id, contact_b_id)
);

CREATE INDEX idx_relationships_contact ON contact_relationships(contact_a_id);
CREATE INDEX idx_relationships_type ON contact_relationships(relationship_type);

-- AI Recommendations
CREATE TABLE recommendations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    type                TEXT NOT NULL,           -- follow_up, connect, re_engage
    priority            TEXT NOT NULL,           -- high, medium, low
    contact_ids         UUID[] NOT NULL,
    reason              TEXT NOT NULL,
    suggested_action    TEXT NOT NULL,
    context             JSONB DEFAULT '{}',
    
    status              TEXT DEFAULT 'pending',  -- pending, done, dismissed, snoozed
    snoozed_until       TIMESTAMPTZ,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    expires_at          TIMESTAMPTZ,
    acted_on_at         TIMESTAMPTZ
);

-- Batch run history
CREATE TABLE batch_runs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    started_at          TIMESTAMPTZ DEFAULT NOW(),
    completed_at        TIMESTAMPTZ,
    status              TEXT DEFAULT 'running',
    messages_processed  INT DEFAULT 0,
    contacts_updated    INT DEFAULT 0,
    recommendations_gen INT DEFAULT 0,
    errors              JSONB DEFAULT '[]',
    langgraph_thread_id TEXT                     -- LangGraph checkpoint reference
);
```

---

## 7. API Endpoints

```
# Dashboard
GET    /api/dashboard/stats
GET    /api/dashboard/activity
GET    /api/dashboard/network-health

# Contacts
GET    /api/contacts                    ?type=investor&sort=score&channel=slack
GET    /api/contacts/:id
GET    /api/contacts/:id/messages
GET    /api/contacts/:id/relationships
GET    /api/contacts/search             ?q=climate+tech (semantic search)
PATCH  /api/contacts/:id                {tags, notes, contact_type override}

# Recommendations
GET    /api/recommendations             ?status=pending&priority=high
PATCH  /api/recommendations/:id         {status: done|dismissed|snoozed}

# Conversations
GET    /api/conversations               ?channel=granola&contact_id=...
GET    /api/conversations/:id

# Meeting Notes (Granola)
GET    /api/meetings                    
GET    /api/meetings/:id
POST   /api/meetings/webhook            (Zapier webhook receiver)

# Graph
GET    /api/graph/clusters
GET    /api/graph/bridges
GET    /api/graph/opportunities

# Batch
POST   /api/batch/run                   (manual trigger)
GET    /api/batch/status
GET    /api/batch/history

# Connectors
GET    /api/connectors/status
POST   /api/connectors/slack/setup
POST   /api/connectors/telegram/setup
POST   /api/connectors/granola/test-webhook
```

---

## 8. Estructura del Proyecto

```
nexus/
├── docker-compose.yml
├── .env.example
├── README.md
├── Makefile                         # make dev, make batch, make migrate
│
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/versions/
│   │
│   ├── app/
│   │   ├── main.py                  # FastAPI app
│   │   ├── config.py                # pydantic-settings
│   │   ├── database.py              # Engine, session, pgvector setup
│   │   │
│   │   ├── models/                  # SQLAlchemy
│   │   │   ├── contact.py
│   │   │   ├── message.py
│   │   │   ├── conversation.py
│   │   │   ├── meeting_note.py
│   │   │   ├── organization.py
│   │   │   ├── relationship.py
│   │   │   └── recommendation.py
│   │   │
│   │   ├── schemas/                 # Pydantic request/response
│   │   │
│   │   ├── api/                     # FastAPI routers
│   │   │   ├── contacts.py
│   │   │   ├── recommendations.py
│   │   │   ├── dashboard.py
│   │   │   ├── meetings.py
│   │   │   ├── graph.py
│   │   │   └── batch.py
│   │   │
│   │   ├── connectors/
│   │   │   ├── base.py              # BaseConnector ABC
│   │   │   ├── slack.py
│   │   │   ├── telegram.py
│   │   │   ├── granola.py           # Webhook receiver + Slack channel parser
│   │   │   └── whatsapp.py          # Phase 2
│   │   │
│   │   ├── agents/                  # LangGraph
│   │   │   ├── graph.py             # build_nexus_graph()
│   │   │   ├── state.py             # NexusState TypedDict
│   │   │   ├── prompts.py           # All LLM prompts
│   │   │   ├── nodes/
│   │   │   │   ├── collector.py
│   │   │   │   ├── extractor.py
│   │   │   │   ├── classifier.py
│   │   │   │   ├── enricher.py      # + subgraph
│   │   │   │   ├── scorer.py
│   │   │   │   ├── graph_analyzer.py
│   │   │   │   ├── recommender.py
│   │   │   │   └── persister.py
│   │   │   └── scoring/
│   │   │       ├── profiles.py      # SCORING_PROFILES
│   │   │       └── formulas.py      # compute_weighted_score()
│   │   │
│   │   └── services/
│   │       ├── embedding.py
│   │       ├── search.py            # Semantic search over contacts
│   │       └── batch_scheduler.py   # APScheduler setup
│   │
│   └── tests/
│       ├── test_graph.py
│       ├── test_scoring.py
│       └── test_connectors.py
│
└── frontend/
    ├── package.json
    ├── vite.config.js
    └── src/
        ├── App.jsx
        ├── api/client.js            # Axios/fetch wrapper
        ├── stores/                  # Zustand
        ├── components/
        │   ├── Dashboard/
        │   ├── Contacts/
        │   ├── Recommendations/
        │   ├── Graph/               # Relationship visualization
        │   └── shared/
        └── hooks/
```

---

## 9. Docker Compose

```yaml
version: "3.9"
services:
  db:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_DB: nexus
      POSTGRES_USER: nexus
      POSTGRES_PASSWORD: nexus
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U nexus"]
      interval: 5s
      timeout: 5s
      retries: 5

  api:
    build: ./backend
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
    ports:
      - "8000:8000"
    env_file: .env
    depends_on:
      db:
        condition: service_healthy
    volumes:
      - ./backend:/app

  frontend:
    build: ./frontend
    command: npm run dev -- --host 0.0.0.0
    ports:
      - "5173:5173"
    depends_on:
      - api
    volumes:
      - ./frontend/src:/app/src

volumes:
  pgdata:
```

---

## 10. Fases de Implementación

### Fase 1 — Foundation + Pipeline Core (Semanas 1-3)
- [ ] Docker Compose con pgvector
- [ ] SQLAlchemy models + Alembic migrations
- [ ] Slack connector (conversations.history)
- [ ] Telegram connector (getUpdates)
- [ ] Granola webhook receiver (Zapier → FastAPI POST)
- [ ] LangGraph: Collector + Extractor nodes
- [ ] LangGraph: Classifier node con perfiles de tipo
- [ ] PostgresSaver checkpointer setup
- [ ] Basic batch runner (manual trigger via API)

### Fase 2 — Intelligence Layer (Semanas 4-5)
- [ ] LangGraph: Enricher subgraph con Tavily
- [ ] LangGraph: Scorer node con perfiles weighted
- [ ] Embedding service (OpenAI text-embedding-3-small)
- [ ] Semantic search endpoint
- [ ] APScheduler batch integration (cada 6h)
- [ ] LangSmith tracing setup

### Fase 3 — Graph + Recommendations (Semanas 6-7)
- [ ] LangGraph: Graph Analyzer node
- [ ] contact_relationships table + detection
- [ ] LangGraph: Recommender node
- [ ] Follow-up detection (decaying scores)
- [ ] Bridge connection detection (topic intersection)
- [ ] Structural hole identification

### Fase 4 — Dashboard (Semanas 8-9)
- [ ] React + Vite scaffold
- [ ] Dashboard view (stats, health, activity)
- [ ] Contacts view (list, detail, search, filter by type)
- [ ] Recommendations view (action cards)
- [ ] Graph visualization (D3.js force graph or similar)
- [ ] Meeting notes view (Granola)

### Fase 5 — Polish + Scale (Semanas 10+)
- [ ] WhatsApp connector
- [ ] Daily digest notification (Slack/Telegram bot)
- [ ] Draft message generation for intros
- [ ] Bulk re-enrichment scheduler
- [ ] Rate limiting and error handling hardening
- [ ] Deploy: Railway (API + DB) + Vercel (frontend)

---

## 11. Costo Estimado Mensual

| Servicio | Uso moderado | Uso intensivo |
|----------|-------------|---------------|
| Claude Sonnet API | ~$15 | ~$45 |
| Embeddings (local) | $0 | $0 |
| Tavily (1K-5K searches) | ~$5-25 | ~$25-50 |
| LangSmith | Free tier | $39/mo |
| Infra (Railway si cloud) | ~$15 | ~$40 |
| Granola (Pro) | $18/mo | $18/mo |
| **Total** | **~$53/mo** | **~$192/mo** |

---

## 12. Decisiones Clave Resumidas

| Decisión | Elección | Razonamiento |
|----------|---------|--------------|
| LangGraph desde día 1 | ✅ Sí | Checkpointing, conditional edges, subgraphs necesarios para producto |
| PostgreSQL vs SQLite | PostgreSQL | LangGraph PostgresSaver unifica checkpoints + data + embeddings |
| LLM | Claude Sonnet 4.5 | Excelente para análisis de conversaciones, zero OpenAI dependency |
| Embeddings | sentence-transformers local | Gratis, sin latencia de red, 384 dims suficiente para <10K contactos |
| Clasificación de contactos | LLM (Claude) | Señales contextuales en conversaciones requieren NLU |
| Scoring | Fórmulas Python | Determinístico, debuggeable, no necesita LLM |
| Enrichment | Tavily | API limpia, incluye LinkedIn/Crunchbase content |
| Granola integration | Zapier webhook | Sin API directa, Zapier es el path oficial |
| Grafo de relaciones | SQL (contact_relationships) | Consultas simples, no necesita Neo4j para <10K nodos |
| Frontend | React | Profesional, reusable, buen ecosistema para dashboards |

---

*Documento v3 — Arquitectura producto-ready con LangGraph, scoring contextual, y grafo de relaciones.*