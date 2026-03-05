"""Extractor node — extracts entities, sentiment, topics, intent from messages via Claude."""

import json
import logging
from typing import Any

from langchain_anthropic import ChatAnthropic

from app.agents.prompts import EXTRACTOR_SYSTEM_PROMPT
from app.agents.state import NexusState
from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

BATCH_SIZE = 20  # Messages per Claude API call


def _build_llm() -> ChatAnthropic:
    return ChatAnthropic(
        model="claude-sonnet-4-5-20250929",
        api_key=settings.anthropic_api_key,
        max_tokens=4096,
        temperature=0,  # Deterministic extraction
    )


def _chunk(lst: list, size: int) -> list[list]:
    return [lst[i : i + size] for i in range(0, len(lst), size)]


async def extractor_node(state: NexusState) -> dict[str, Any]:
    """Extract structured information from raw messages using Claude."""
    all_messages = list(state.get("raw_messages", [])) + list(state.get("granola_notes", []))

    if not all_messages:
        logger.info("Extractor: no messages to process")
        return {"extracted_entities": [], "batch_metadata": {"extraction_count": 0}}

    llm = _build_llm()
    all_extractions: list[dict[str, Any]] = []
    errors: list[str] = []

    for batch_idx, batch in enumerate(_chunk(all_messages, BATCH_SIZE)):
        # Build a simplified view of each message for the LLM
        batch_input = [
            {
                "index": i,
                "channel": msg["channel"],
                "sender": msg["sender_name"],
                "content": msg["content"][:2000],  # Truncate very long messages
                "sent_at": msg["sent_at"],
            }
            for i, msg in enumerate(batch)
        ]

        try:
            from langchain_core.messages import HumanMessage, SystemMessage

            response = await llm.ainvoke(
                [
                    SystemMessage(content=EXTRACTOR_SYSTEM_PROMPT),
                    HumanMessage(content=json.dumps(batch_input, ensure_ascii=False)),
                ]
            )
            text = response.content if isinstance(response.content, str) else str(response.content)

            # Strip markdown code fences if present
            text = text.strip()
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
                text = text.strip()

            parsed = json.loads(text)
            raw_extractions: list[dict] = parsed.get("extractions", [])

            # Merge back with original message data
            for extraction in raw_extractions:
                idx = extraction.get("message_index", 0)
                if 0 <= idx < len(batch):
                    original = batch[idx]
                    all_extractions.append(
                        {
                            "channel": original["channel"],
                            "channel_msg_id": original["channel_msg_id"],
                            "sender_name": original["sender_name"],
                            "sender_id": original["sender_id"],
                            "sent_at": original["sent_at"],
                            "content": original["content"],
                            "entities": extraction.get("entities", []),
                            "sentiment": extraction.get("sentiment", 0.0),
                            "topics": extraction.get("topics", []),
                            "intent": extraction.get("intent", "casual"),
                            "key_quotes": extraction.get("key_quotes", []),
                            "metadata": original.get("metadata", {}),
                        }
                    )

            logger.info(
                "Extractor: batch %d/%d — extracted from %d messages",
                batch_idx + 1,
                len(_chunk(all_messages, BATCH_SIZE)),
                len(raw_extractions),
            )

        except json.JSONDecodeError as exc:
            error = f"Extractor: JSON parse error in batch {batch_idx}: {exc}"
            logger.error(error)
            errors.append(error)
        except Exception as exc:
            error = f"Extractor: API error in batch {batch_idx}: {exc}"
            logger.error(error)
            errors.append(error)

    return {
        "extracted_entities": all_extractions,
        "batch_metadata": {"extraction_count": len(all_extractions)},
        "processing_errors": errors,
    }
