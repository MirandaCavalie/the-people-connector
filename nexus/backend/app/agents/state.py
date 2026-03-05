"""NexusState — the LangGraph graph state TypedDict."""

import operator
from typing import Annotated, Any, Literal, TypedDict


def merge_dicts(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Custom reducer: merges two dicts (b keys overwrite a keys)."""
    return {**a, **b}


class ContactProfile(TypedDict):
    """Classified contact profile produced by the Classifier node."""

    id: str                      # Temporary ID (name-based) until persisted
    name: str
    org: str
    role: str
    contact_type: Literal[
        "investor", "founder", "operator",
        "connector", "mentor", "mentor_seeker", "unknown"
    ]
    contact_types: list[str]     # Secondary types
    type_confidence: float       # 0.0 - 1.0
    channels: list[str]          # e.g. ["slack", "telegram"]
    signals: dict[str, Any]      # Type-specific value signals
    enrichment: dict[str, Any]   # Tavily/web results (Phase 2)
    score: float
    trend: str


class NexusState(TypedDict):
    # --- Inputs (set by Collector, read-only afterward) ---
    raw_messages: list[dict[str, Any]]       # NormalizedMessage dicts from all channels
    granola_notes: list[dict[str, Any]]      # NormalizedMessage dicts from Granola

    # --- Pipeline outputs (accumulated across nodes via operator.add) ---
    extracted_entities: Annotated[list[dict[str, Any]], operator.add]
    classified_contacts: Annotated[list[ContactProfile], operator.add]
    enrichment_results: Annotated[list[dict[str, Any]], operator.add]
    recommendations: Annotated[list[dict[str, Any]], operator.add]
    processing_errors: Annotated[list[str], operator.add]

    # --- Analysis outputs (last-write-wins — set by single nodes) ---
    scores: dict[str, float]          # contact_id -> score
    graph_analysis: dict[str, Any]    # Relationship graph metrics (Phase 3)

    # --- Control flow (last-write-wins) ---
    contacts_needing_enrichment: list[str]   # Contact IDs for Enricher (Phase 2)
    contacts_needing_classification: list[str]

    # --- Batch metadata (dict reducer: keys are merged, not replaced) ---
    batch_metadata: Annotated[dict[str, Any], merge_dicts]
