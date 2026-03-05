"""Telegram connector — batch polling via getUpdates with offset persistence."""

import logging
from datetime import datetime, timezone

import httpx

from app.config import Settings
from app.connectors.base import BaseConnector, NormalizedMessage

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"


class TelegramConnector(BaseConnector):
    def __init__(self, settings: Settings, last_update_id: int = 0) -> None:
        self._token = settings.telegram_bot_token
        self._chat_ids = set(settings.telegram_chat_id_list)
        # last_update_id is loaded from DB (ConnectorState) before each batch run
        self.last_update_id = last_update_id

    @property
    def _base_url(self) -> str:
        return f"{TELEGRAM_API_BASE}/bot{self._token}"

    async def fetch_messages(self, since: datetime) -> list[NormalizedMessage]:
        """Fetch updates since last_update_id. `since` is used as a secondary filter."""
        if not self._token:
            logger.warning("Telegram: no bot token configured, skipping")
            return []

        messages: list[NormalizedMessage] = []
        offset = self.last_update_id + 1 if self.last_update_id else 0

        async with httpx.AsyncClient(timeout=30.0) as client:
            while True:
                try:
                    response = await client.get(
                        f"{self._base_url}/getUpdates",
                        params={
                            "offset": offset,
                            "limit": 100,
                            "timeout": 0,  # Non-blocking poll
                            "allowed_updates": ["message"],
                        },
                    )
                    response.raise_for_status()
                    data = response.json()
                except httpx.HTTPError as exc:
                    logger.error("Telegram HTTP error: %s", exc)
                    break

                if not data.get("ok"):
                    logger.error("Telegram API error: %s", data)
                    break

                updates: list[dict] = data.get("result", [])
                if not updates:
                    break

                for update in updates:
                    msg = update.get("message")
                    if not msg:
                        continue

                    update_id: int = update["update_id"]
                    chat = msg.get("chat", {})
                    chat_id: int = chat.get("id", 0)

                    # Filter to configured chats (empty set = accept all)
                    if self._chat_ids and chat_id not in self._chat_ids:
                        self.last_update_id = max(self.last_update_id, update_id)
                        offset = update_id + 1
                        continue

                    # Extract text (regular message or media caption)
                    text = msg.get("text") or msg.get("caption")
                    if not text:
                        self.last_update_id = max(self.last_update_id, update_id)
                        offset = update_id + 1
                        continue

                    sent_at_unix: int = msg.get("date", 0)
                    sent_at = datetime.fromtimestamp(sent_at_unix, tz=timezone.utc)

                    # Secondary date filter
                    if sent_at < since.replace(tzinfo=timezone.utc):
                        self.last_update_id = max(self.last_update_id, update_id)
                        offset = update_id + 1
                        continue

                    from_user = msg.get("from", {})
                    sender_name = (
                        " ".join(
                            filter(
                                None,
                                [from_user.get("first_name"), from_user.get("last_name")],
                            )
                        )
                        or from_user.get("username")
                        or str(from_user.get("id", "unknown"))
                    )

                    messages.append(
                        NormalizedMessage(
                            channel="telegram",
                            channel_msg_id=str(update_id),
                            sender_name=sender_name,
                            sender_id=str(from_user.get("id", "unknown")),
                            content=text,
                            sent_at=sent_at.isoformat(),
                            metadata={
                                "chat_id": chat_id,
                                "chat_type": chat.get("type"),
                                "chat_title": chat.get("title"),
                                "message_id": msg.get("message_id"),
                                "username": from_user.get("username"),
                            },
                        )
                    )

                    self.last_update_id = max(self.last_update_id, update_id)
                    offset = update_id + 1

                # If we got fewer than 100 updates, we've caught up
                if len(updates) < 100:
                    break

        return messages
