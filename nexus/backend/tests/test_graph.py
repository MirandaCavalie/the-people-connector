"""Tests for LangGraph nodes — mocked LLM and DB calls."""

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.state import NexusState


# ---------------------------------------------------------------------------
# Extractor node tests
# ---------------------------------------------------------------------------


class TestExtractorNode:
    @pytest.mark.asyncio
    async def test_returns_empty_on_no_messages(self) -> None:
        from app.agents.nodes.extractor import extractor_node

        state: NexusState = {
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
            "batch_metadata": {},
        }
        result = await extractor_node(state)
        assert result["extracted_entities"] == []
        assert result["batch_metadata"]["extraction_count"] == 0

    @pytest.mark.asyncio
    async def test_extracts_entities_from_messages(self) -> None:
        from app.agents.nodes.extractor import extractor_node

        mock_response = {
            "extractions": [
                {
                    "message_index": 0,
                    "entities": [
                        {"name": "Sarah Chen", "type": "person", "context": "VC partner"}
                    ],
                    "sentiment": 0.8,
                    "topics": ["fundraising", "series_a"],
                    "intent": "update",
                    "key_quotes": [],
                }
            ]
        }

        mock_llm_response = MagicMock()
        mock_llm_response.content = json.dumps(mock_response)

        with patch("app.agents.nodes.extractor._build_llm") as mock_build:
            mock_llm = AsyncMock()
            mock_llm.ainvoke = AsyncMock(return_value=mock_llm_response)
            mock_build.return_value = mock_llm

            state: NexusState = {
                "raw_messages": [
                    {
                        "channel": "slack",
                        "channel_msg_id": "C01:1741000001.000",
                        "sender_name": "Miranda",
                        "sender_id": "U01",
                        "content": "Met Sarah Chen from Sequoia — she's interested in leading Series A!",
                        "sent_at": "2026-03-04T10:00:00+00:00",
                        "metadata": {},
                    }
                ],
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
                "batch_metadata": {},
            }

            result = await extractor_node(state)

        assert len(result["extracted_entities"]) == 1
        entity = result["extracted_entities"][0]
        assert entity["channel"] == "slack"
        assert entity["sender_name"] == "Miranda"
        assert entity["sentiment"] == 0.8
        assert entity["topics"] == ["fundraising", "series_a"]
        assert any(e["name"] == "Sarah Chen" for e in entity["entities"])

    @pytest.mark.asyncio
    async def test_handles_llm_json_error_gracefully(self) -> None:
        from app.agents.nodes.extractor import extractor_node

        mock_llm_response = MagicMock()
        mock_llm_response.content = "not valid json"

        with patch("app.agents.nodes.extractor._build_llm") as mock_build:
            mock_llm = AsyncMock()
            mock_llm.ainvoke = AsyncMock(return_value=mock_llm_response)
            mock_build.return_value = mock_llm

            state: NexusState = {
                "raw_messages": [
                    {
                        "channel": "slack",
                        "channel_msg_id": "C01:1741000001.000",
                        "sender_name": "Miranda",
                        "sender_id": "U01",
                        "content": "Test message",
                        "sent_at": "2026-03-04T10:00:00+00:00",
                        "metadata": {},
                    }
                ],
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
                "batch_metadata": {},
            }

            result = await extractor_node(state)

        # Errors are accumulated in state, not raised
        assert len(result["processing_errors"]) > 0
        assert "JSON" in result["processing_errors"][0]


# ---------------------------------------------------------------------------
# Classifier node tests
# ---------------------------------------------------------------------------


class TestClassifierNode:
    @pytest.mark.asyncio
    async def test_returns_empty_on_no_extractions(self) -> None:
        from app.agents.nodes.classifier import classifier_node

        state: NexusState = {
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
            "batch_metadata": {},
        }
        result = await classifier_node(state)
        assert result["classified_contacts"] == []
        assert result["contacts_needing_enrichment"] == []

    @pytest.mark.asyncio
    async def test_classifies_investor(self) -> None:
        from app.agents.nodes.classifier import classifier_node

        mock_classification = {
            "primary_type": "investor",
            "secondary_types": [],
            "type_confidence": 0.92,
            "org": "Sequoia Capital",
            "role": "Partner",
            "signals": {"sector_focus": "enterprise SaaS", "lead_investor": True},
            "reasoning": "Mentioned leading rounds and fund deployment",
        }

        mock_llm_response = MagicMock()
        mock_llm_response.content = json.dumps(mock_classification)

        with patch("app.agents.nodes.classifier._build_llm") as mock_build:
            mock_llm = AsyncMock()
            mock_llm.ainvoke = AsyncMock(return_value=mock_llm_response)
            mock_build.return_value = mock_llm

            state: NexusState = {
                "raw_messages": [],
                "granola_notes": [],
                "extracted_entities": [
                    {
                        "channel": "slack",
                        "channel_msg_id": "C01:1741000001.000",
                        "sender_name": "Sarah Chen",
                        "sender_id": "U01",
                        "content": "I'm looking to deploy $5M into Series A rounds this quarter",
                        "sent_at": "2026-03-04T10:00:00+00:00",
                        "entities": [],
                        "sentiment": 0.5,
                        "topics": ["fundraising"],
                        "intent": "update",
                        "metadata": {},
                    }
                ],
                "classified_contacts": [],
                "enrichment_results": [],
                "recommendations": [],
                "processing_errors": [],
                "scores": {},
                "graph_analysis": {},
                "contacts_needing_enrichment": [],
                "contacts_needing_classification": [],
                "batch_metadata": {},
            }

            result = await classifier_node(state)

        assert len(result["classified_contacts"]) == 1
        contact = result["classified_contacts"][0]
        assert contact["name"] == "Sarah Chen"
        assert contact["contact_type"] == "investor"
        assert contact["type_confidence"] == 0.92
        assert contact["signals"]["lead_investor"] is True
        assert "sarah_chen" in result["contacts_needing_enrichment"]


# ---------------------------------------------------------------------------
# Deduplication tests
# ---------------------------------------------------------------------------


class TestDeduplication:
    def test_dedup_removes_duplicates(self) -> None:
        from app.agents.nodes.collector import _deduplicate

        messages = [
            {"channel": "slack", "channel_msg_id": "C01:001", "content": "first"},
            {"channel": "slack", "channel_msg_id": "C01:001", "content": "duplicate"},
            {"channel": "slack", "channel_msg_id": "C01:002", "content": "second"},
        ]
        result = _deduplicate(messages)
        assert len(result) == 2
        assert result[0]["content"] == "first"  # First occurrence preserved
        assert result[1]["content"] == "second"

    def test_dedup_different_channels_not_deduped(self) -> None:
        from app.agents.nodes.collector import _deduplicate

        messages = [
            {"channel": "slack", "channel_msg_id": "001", "content": "slack msg"},
            {"channel": "telegram", "channel_msg_id": "001", "content": "telegram msg"},
        ]
        result = _deduplicate(messages)
        assert len(result) == 2
