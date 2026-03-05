"""Classifier node — classifies contacts by type and detects value signals via Claude."""

import json
import logging
from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.prompts import CLASSIFIER_SYSTEM_PROMPT
from app.agents.state import ContactProfile, NexusState
from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


def _build_llm() -> ChatAnthropic:
    return ChatAnthropic(
        model="claude-sonnet-4-5-20250929",
        api_key=settings.anthropic_api_key,
        max_tokens=1024,
        temperature=0,
    )


def _aggregate_contacts_from_extractions(
    extractions: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Group extractions by mentioned person name to build per-contact context."""
    contacts: dict[str, dict[str, Any]] = {}

    for extraction in extractions:
        # The sender is a contact
        sender_name = extraction["sender_name"]
        if sender_name and sender_name not in ("granola", "unknown", "bot"):
            if sender_name not in contacts:
                contacts[sender_name] = {
                    "name": sender_name,
                    "sender_id": extraction["sender_id"],
                    "channels": set(),
                    "messages": [],
                    "mentioned_orgs": [],
                }
            contacts[sender_name]["channels"].add(extraction["channel"])
            contacts[sender_name]["messages"].append(
                {
                    "content": extraction["content"][:500],
                    "topics": extraction.get("topics", []),
                    "intent": extraction.get("intent"),
                    "sentiment": extraction.get("sentiment", 0),
                }
            )

        # Also pick up mentioned entities as potential contacts
        for entity in extraction.get("entities", []):
            if entity.get("type") != "person":
                continue
            name = entity.get("name", "").strip()
            if not name or name == sender_name:
                continue
            if name not in contacts:
                contacts[name] = {
                    "name": name,
                    "sender_id": "",
                    "channels": set(),
                    "messages": [],
                    "mentioned_orgs": [],
                    "mentioned_context": [],
                }
            contacts[name].setdefault("mentioned_context", []).append(
                entity.get("context", "")
            )

    # Convert sets to lists for JSON serialization
    for contact in contacts.values():
        contact["channels"] = list(contact["channels"])

    return contacts


def _make_contact_id(name: str) -> str:
    """Generate a temporary string ID for a contact before DB insertion."""
    return name.lower().replace(" ", "_").replace(".", "")


async def classifier_node(state: NexusState) -> dict[str, Any]:
    """Classify contacts by type and detect value signals."""
    extractions = state.get("extracted_entities", [])
    if not extractions:
        logger.info("Classifier: no extractions to classify")
        return {
            "classified_contacts": [],
            "contacts_needing_enrichment": [],
            "batch_metadata": {"classified_count": 0},
        }

    contact_contexts = _aggregate_contacts_from_extractions(extractions)
    if not contact_contexts:
        return {
            "classified_contacts": [],
            "contacts_needing_enrichment": [],
            "batch_metadata": {"classified_count": 0},
        }

    llm = _build_llm()
    classified: list[ContactProfile] = []
    errors: list[str] = []

    for name, context in contact_contexts.items():
        user_content = json.dumps(
            {
                "name": name,
                "channels": context["channels"],
                "recent_messages": context["messages"][:10],  # Last 10 messages
                "mentioned_contexts": context.get("mentioned_context", [])[:5],
            },
            ensure_ascii=False,
        )

        try:
            response = await llm.ainvoke(
                [
                    SystemMessage(content=CLASSIFIER_SYSTEM_PROMPT),
                    HumanMessage(content=user_content),
                ]
            )
            text = response.content if isinstance(response.content, str) else str(response.content)
            text = text.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()

            result = json.loads(text)
            contact_id = _make_contact_id(name)

            profile = ContactProfile(
                id=contact_id,
                name=name,
                org=result.get("org", ""),
                role=result.get("role", ""),
                contact_type=result.get("primary_type", "unknown"),
                contact_types=result.get("secondary_types", []),
                type_confidence=float(result.get("type_confidence", 0.0)),
                channels=context["channels"],
                signals=result.get("signals", {}),
                enrichment={},
                score=0.0,
                trend="unknown",
            )
            classified.append(profile)
            logger.debug(
                "Classifier: %s → %s (confidence=%.2f)",
                name,
                profile["contact_type"],
                profile["type_confidence"],
            )

        except json.JSONDecodeError as exc:
            error = f"Classifier: JSON parse error for {name}: {exc}"
            logger.error(error)
            errors.append(error)
        except Exception as exc:
            error = f"Classifier: API error for {name}: {exc}"
            logger.error(error)
            errors.append(error)

    # All classified contacts need enrichment check (Phase 2 will filter by staleness)
    needs_enrichment = [c["id"] for c in classified if c["contact_type"] != "unknown"]

    logger.info(
        "Classifier: classified %d contacts, %d need enrichment",
        len(classified),
        len(needs_enrichment),
    )

    return {
        "classified_contacts": classified,
        "contacts_needing_enrichment": needs_enrichment,
        "batch_metadata": {"classified_count": len(classified)},
        "processing_errors": errors,
    }
