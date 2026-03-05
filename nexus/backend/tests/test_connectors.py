"""Unit tests for connectors — all API calls are mocked."""

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.connectors.base import NormalizedMessage
from app.connectors.granola import parse_granola_payload
from app.connectors.slack import SlackConnector
from app.connectors.telegram import TelegramConnector


# ---------------------------------------------------------------------------
# Granola payload parser tests (pure function, no mocking needed)
# ---------------------------------------------------------------------------


class TestGranolaPayloadParser:
    def test_full_payload(self, sample_granola_payload: dict) -> None:
        result = parse_granola_payload(sample_granola_payload)
        assert result["title"] == "Intro Call: Nexus x Andreessen Horowitz"
        assert len(result["participant_names"]) == 3
        assert "Miranda Founder" in result["participant_names"]
        assert len(result["action_items"]) == 3
        assert result["action_items"][0]["text"] == "Send deck to Ben by EOW"
        assert result["meeting_date"] is not None

    def test_empty_payload_handled_gracefully(self) -> None:
        result = parse_granola_payload({})
        assert result["title"] is None
        assert result["participant_names"] == []
        assert result["action_items"] == []
        assert result["transcript_highlights"] == []
        assert result["meeting_date"] is None

    def test_action_items_as_string(self) -> None:
        payload = {
            "action_items": "Follow up with Alice\nSend deck to Bob",
        }
        result = parse_granola_payload(payload)
        assert len(result["action_items"]) == 2
        assert result["action_items"][0]["text"] == "Follow up with Alice"

    def test_participants_as_comma_string(self) -> None:
        result = parse_granola_payload({"participants": "Alice, Bob, Carol"})
        assert result["participant_names"] == ["Alice", "Bob", "Carol"]

    def test_participants_as_list_of_dicts(self) -> None:
        result = parse_granola_payload(
            {"participants": [{"name": "Alice"}, {"email": "bob@example.com"}]}
        )
        assert "Alice" in result["participant_names"]
        assert "bob@example.com" in result["participant_names"]

    def test_unix_timestamp_date(self) -> None:
        result = parse_granola_payload({"date": 1741000000})
        assert result["meeting_date"] is not None
        assert result["meeting_date"].tzinfo is not None

    def test_unknown_fields_preserved_in_raw_payload(self) -> None:
        payload = {"unknown_field": "some_value", "another_unknown": 42}
        result = parse_granola_payload(payload)
        assert result["raw_payload"]["unknown_field"] == "some_value"
        assert result["raw_payload"]["another_unknown"] == 42

    def test_dedup_id_extraction(self) -> None:
        # Try different field names for granola_id
        assert parse_granola_payload({"id": "abc123"})["granola_id"] == "abc123"
        assert parse_granola_payload({"granola_id": "abc123"})["granola_id"] == "abc123"
        assert parse_granola_payload({"meeting_id": "abc123"})["granola_id"] == "abc123"
        assert parse_granola_payload({})["granola_id"] is None


# ---------------------------------------------------------------------------
# Slack connector tests
# ---------------------------------------------------------------------------


class TestSlackConnector:
    @pytest.fixture
    def connector(self, mock_settings) -> SlackConnector:
        return SlackConnector(mock_settings)

    @pytest.mark.asyncio
    async def test_fetch_messages_no_channels(self, mock_settings) -> None:
        mock_settings.slack_channels = ""
        connector = SlackConnector(mock_settings)
        result = await connector.fetch_messages(datetime.now(timezone.utc))
        assert result == []

    @pytest.mark.asyncio
    async def test_fetch_messages_normalizes_format(
        self, connector: SlackConnector, sample_slack_message: dict
    ) -> None:
        mock_history_response = {
            "messages": [sample_slack_message],
            "has_more": False,
        }
        mock_user_response = {
            "user": {
                "profile": {"display_name": "Alice Test", "real_name": "Alice Test"},
                "name": "alice",
            }
        }

        connector._client.conversations_history = AsyncMock(
            return_value=mock_history_response
        )
        connector._client.users_info = AsyncMock(return_value=mock_user_response)

        since = datetime(2026, 1, 1, tzinfo=timezone.utc)
        results = await connector.fetch_messages(since)

        assert len(results) == 2  # Two configured channels (C01TEST, C02TEST)
        msg = results[0]
        assert msg["channel"] == "slack"
        assert msg["sender_name"] == "Alice Test"
        assert "Sarah Chen" in msg["content"]
        assert ":" in msg["channel_msg_id"]  # channel_id:ts format

    @pytest.mark.asyncio
    async def test_fetch_reverses_newest_first_order(
        self, connector: SlackConnector
    ) -> None:
        """Slack returns newest-first; connector must reverse to chronological."""
        messages = [
            {"type": "message", "user": "U01", "text": "Third", "ts": "1741000003.000"},
            {"type": "message", "user": "U01", "text": "Second", "ts": "1741000002.000"},
            {"type": "message", "user": "U01", "text": "First", "ts": "1741000001.000"},
        ]
        connector._client.conversations_history = AsyncMock(
            return_value={"messages": messages, "has_more": False}
        )
        connector._client.users_info = AsyncMock(
            return_value={"user": {"profile": {"display_name": "User"}, "name": "user"}}
        )
        # Only use one channel for this test
        connector._channels = ["C01TEST"]

        results = await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))
        assert results[0]["content"] == "First"
        assert results[1]["content"] == "Second"
        assert results[2]["content"] == "Third"

    @pytest.mark.asyncio
    async def test_skips_empty_messages(self, connector: SlackConnector) -> None:
        messages = [
            {"type": "message", "user": "U01", "text": "", "ts": "1741000001.000"},
            {"type": "message", "user": "U01", "text": "Real message", "ts": "1741000002.000"},
        ]
        connector._client.conversations_history = AsyncMock(
            return_value={"messages": messages, "has_more": False}
        )
        connector._client.users_info = AsyncMock(
            return_value={"user": {"profile": {"display_name": "User"}, "name": "user"}}
        )
        connector._channels = ["C01TEST"]

        results = await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))
        assert len(results) == 1
        assert results[0]["content"] == "Real message"

    @pytest.mark.asyncio
    async def test_user_id_resolved_with_cache(self, connector: SlackConnector) -> None:
        """Each user ID should only call users_info once."""
        messages = [
            {"type": "message", "user": "U01", "text": "Hello", "ts": "1741000001.000"},
            {"type": "message", "user": "U01", "text": "World", "ts": "1741000002.000"},
        ]
        connector._client.conversations_history = AsyncMock(
            return_value={"messages": messages, "has_more": False}
        )
        connector._client.users_info = AsyncMock(
            return_value={"user": {"profile": {"display_name": "Alice"}, "name": "alice"}}
        )
        connector._channels = ["C01TEST"]

        await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))
        # users_info called only once despite 2 messages from same user
        connector._client.users_info.assert_awaited_once()


# ---------------------------------------------------------------------------
# Telegram connector tests
# ---------------------------------------------------------------------------


class TestTelegramConnector:
    @pytest.fixture
    def connector(self, mock_settings) -> TelegramConnector:
        return TelegramConnector(mock_settings, last_update_id=0)

    @pytest.mark.asyncio
    async def test_fetch_messages_no_token(self, mock_settings) -> None:
        mock_settings.telegram_bot_token = ""
        connector = TelegramConnector(mock_settings)
        result = await connector.fetch_messages(datetime.now(timezone.utc))
        assert result == []

    @pytest.mark.asyncio
    async def test_fetch_messages_normalizes_format(
        self, connector: TelegramConnector, sample_telegram_update: dict
    ) -> None:
        import respx
        import httpx

        with respx.mock:
            respx.get("https://api.telegram.org/bot123:test/getUpdates").mock(
                return_value=httpx.Response(
                    200, json={"ok": True, "result": [sample_telegram_update]}
                )
            )

            results = await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))

        assert len(results) == 1
        msg = results[0]
        assert msg["channel"] == "telegram"
        assert msg["channel_msg_id"] == "987654"
        assert msg["sender_name"] == "Alex Founder"
        assert "Marcus Lee" in msg["content"]
        assert msg["metadata"]["chat_id"] == 12345

    @pytest.mark.asyncio
    async def test_last_update_id_advances(
        self, connector: TelegramConnector, sample_telegram_update: dict
    ) -> None:
        import respx
        import httpx

        with respx.mock:
            respx.get("https://api.telegram.org/bot123:test/getUpdates").mock(
                return_value=httpx.Response(
                    200, json={"ok": True, "result": [sample_telegram_update]}
                )
            )
            await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))

        assert connector.last_update_id == 987654

    @pytest.mark.asyncio
    async def test_filters_by_chat_id(
        self, connector: TelegramConnector, sample_telegram_update: dict
    ) -> None:
        """Messages from non-configured chat IDs should be filtered out."""
        import respx
        import httpx

        # Configure connector to only accept chat 99999, but message is from 12345
        connector._chat_ids = {99999}

        with respx.mock:
            respx.get("https://api.telegram.org/bot123:test/getUpdates").mock(
                return_value=httpx.Response(
                    200, json={"ok": True, "result": [sample_telegram_update]}
                )
            )
            results = await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))

        assert results == []

    @pytest.mark.asyncio
    async def test_extracts_caption_from_media(self, connector: TelegramConnector) -> None:
        """Should extract caption when text is absent (media messages)."""
        import respx
        import httpx

        update_with_caption = {
            "update_id": 111,
            "message": {
                "message_id": 1,
                "from": {"id": 12345, "first_name": "Alex"},
                "chat": {"id": 12345, "type": "private"},
                "date": 1741000000,
                "photo": [{"file_id": "abc"}],
                "caption": "Look at this deck!",
            },
        }

        with respx.mock:
            respx.get("https://api.telegram.org/bot123:test/getUpdates").mock(
                return_value=httpx.Response(
                    200, json={"ok": True, "result": [update_with_caption]}
                )
            )
            results = await connector.fetch_messages(datetime(2026, 1, 1, tzinfo=timezone.utc))

        assert len(results) == 1
        assert results[0]["content"] == "Look at this deck!"
