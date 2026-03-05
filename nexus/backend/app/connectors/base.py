"""Shared connector interface and NormalizedMessage type."""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, TypedDict


class NormalizedMessage(TypedDict):
    """Common message format produced by all connectors.

    Using TypedDict (not dataclass) for clean JSON serialization into LangGraph state.
    """

    channel: str          # "slack" | "telegram" | "granola"
    channel_msg_id: str   # Stable dedup key (Slack ts, Telegram update_id, Granola ID)
    sender_name: str
    sender_id: str        # Channel-specific user/chat identifier
    content: str
    sent_at: str          # ISO 8601 UTC string (datetime serialized for LangGraph state)
    metadata: dict[str, Any]  # Channel-specific extras


class BaseConnector(ABC):
    @abstractmethod
    async def fetch_messages(self, since: datetime) -> list[NormalizedMessage]:
        """Fetch and normalize messages received after `since`."""
        ...
