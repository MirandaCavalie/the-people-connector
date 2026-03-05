"""Slack connector — fetches messages via conversations.history."""

import logging
from datetime import datetime, timezone

from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

from app.config import Settings
from app.connectors.base import BaseConnector, NormalizedMessage

logger = logging.getLogger(__name__)


class SlackConnector(BaseConnector):
    def __init__(self, settings: Settings) -> None:
        self._client = AsyncWebClient(token=settings.slack_bot_token)
        self._channels = settings.slack_channel_list
        # In-process cache for user ID → display name (cleared per batch run)
        self._user_cache: dict[str, str] = {}

    async def fetch_messages(self, since: datetime) -> list[NormalizedMessage]:
        """Fetch all new messages from configured channels since `since`."""
        if not self._channels:
            logger.warning("Slack: no channels configured, skipping")
            return []

        all_messages: list[NormalizedMessage] = []
        # Convert datetime to Unix timestamp string expected by Slack API
        oldest = str(since.replace(tzinfo=timezone.utc).timestamp())

        for channel_id in self._channels:
            try:
                msgs = await self._fetch_channel(channel_id, oldest)
                all_messages.extend(msgs)
            except SlackApiError as exc:
                logger.error("Slack API error for channel %s: %s", channel_id, exc)

        return all_messages

    async def _fetch_channel(
        self, channel_id: str, oldest: str
    ) -> list[NormalizedMessage]:
        messages: list[NormalizedMessage] = []
        cursor: str | None = None

        while True:
            kwargs: dict = {
                "channel": channel_id,
                "oldest": oldest,
                "limit": 200,
            }
            if cursor:
                kwargs["cursor"] = cursor

            response = await self._client.conversations_history(**kwargs)
            raw_messages: list[dict] = response.get("messages", [])

            # Slack returns messages newest-first — reverse to get chronological order
            for msg in reversed(raw_messages):
                if msg.get("type") != "message":
                    continue
                if not msg.get("text"):
                    continue  # Skip empty messages (file uploads, etc.)

                user_id: str = msg.get("user", msg.get("bot_id", "unknown"))
                sender_name = await self._resolve_user(user_id)

                messages.append(
                    NormalizedMessage(
                        channel="slack",
                        channel_msg_id=f"{channel_id}:{msg['ts']}",
                        sender_name=sender_name,
                        sender_id=user_id,
                        content=msg["text"],
                        sent_at=datetime.fromtimestamp(
                            float(msg["ts"]), tz=timezone.utc
                        ).isoformat(),
                        metadata={
                            "channel_id": channel_id,
                            "ts": msg["ts"],
                            "thread_ts": msg.get("thread_ts"),
                            "subtype": msg.get("subtype"),
                            "reactions": msg.get("reactions", []),
                        },
                    )
                )

            has_more: bool = response.get("has_more", False)
            if not has_more:
                break
            cursor = response.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break

        return messages

    async def _resolve_user(self, user_id: str) -> str:
        """Resolve Slack user ID to display name, with caching."""
        if user_id in self._user_cache:
            return self._user_cache[user_id]
        if user_id.startswith("B"):
            # Bot user — don't call users.info
            self._user_cache[user_id] = f"bot:{user_id}"
            return self._user_cache[user_id]
        try:
            response = await self._client.users_info(user=user_id)
            user = response.get("user", {})
            name = (
                user.get("profile", {}).get("display_name")
                or user.get("profile", {}).get("real_name")
                or user.get("name")
                or user_id
            )
            self._user_cache[user_id] = name
            return name
        except SlackApiError:
            self._user_cache[user_id] = user_id
            return user_id
