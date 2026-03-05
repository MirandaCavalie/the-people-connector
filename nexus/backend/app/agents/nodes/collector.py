"""Collector node — orchestrates all connectors and deduplicates messages."""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.state import NexusState
from app.config import get_settings
from app.connectors.granola import fetch_pending_granola_notes
from app.connectors.slack import SlackConnector
from app.connectors.telegram import TelegramConnector
from app.models.connector_state import ConnectorState

logger = logging.getLogger(__name__)
settings = get_settings()

# Default lookback window if no last_sync in batch_metadata
DEFAULT_LOOKBACK_HOURS = 24


async def _load_telegram_offset(session: AsyncSession) -> int:
    result = await session.execute(
        select(ConnectorState).where(ConnectorState.key == "telegram_last_update_id")
    )
    row = result.scalar_one_or_none()
    return int(row.value) if row else 0


async def _save_telegram_offset(session: AsyncSession, offset: int) -> None:
    result = await session.execute(
        select(ConnectorState).where(ConnectorState.key == "telegram_last_update_id")
    )
    row = result.scalar_one_or_none()
    if row:
        row.value = str(offset)
    else:
        session.add(ConnectorState(key="telegram_last_update_id", value=str(offset)))
    await session.commit()


def _deduplicate(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove duplicate messages by (channel, channel_msg_id)."""
    seen: set[tuple[str, str]] = set()
    deduped: list[dict[str, Any]] = []
    for msg in messages:
        key = (msg["channel"], msg["channel_msg_id"])
        if key not in seen:
            seen.add(key)
            deduped.append(msg)
    return deduped


async def collector_node(state: NexusState, db_session: AsyncSession) -> dict[str, Any]:
    """Fetch new messages from Slack, Telegram, and Granola."""
    batch_meta = state.get("batch_metadata", {})
    last_sync_str: str | None = batch_meta.get("last_sync")

    if last_sync_str:
        since = datetime.fromisoformat(last_sync_str).replace(tzinfo=timezone.utc)
    else:
        since = datetime.now(timezone.utc) - timedelta(hours=DEFAULT_LOOKBACK_HOURS)

    all_messages: list[dict[str, Any]] = []
    errors: list[str] = []

    # --- Slack ---
    try:
        slack = SlackConnector(settings)
        slack_msgs = await slack.fetch_messages(since)
        all_messages.extend(slack_msgs)
        logger.info("Collector: Slack fetched %d messages", len(slack_msgs))
    except Exception as exc:
        msg = f"Slack connector error: {exc}"
        logger.error(msg)
        errors.append(msg)

    # --- Telegram ---
    try:
        last_update_id = await _load_telegram_offset(db_session)
        telegram = TelegramConnector(settings, last_update_id=last_update_id)
        telegram_msgs = await telegram.fetch_messages(since)
        all_messages.extend(telegram_msgs)
        logger.info("Collector: Telegram fetched %d messages", len(telegram_msgs))
        # Persist updated offset
        if telegram.last_update_id > last_update_id:
            await _save_telegram_offset(db_session, telegram.last_update_id)
    except Exception as exc:
        msg = f"Telegram connector error: {exc}"
        logger.error(msg)
        errors.append(msg)

    # --- Granola ---
    try:
        granola_msgs = await fetch_pending_granola_notes(db_session)
        logger.info("Collector: Granola fetched %d pending notes", len(granola_msgs))
    except Exception as exc:
        msg = f"Granola connector error: {exc}"
        logger.error(msg)
        errors.append(msg)
        granola_msgs = []

    deduped = _deduplicate(all_messages)

    return {
        "raw_messages": deduped,
        "granola_notes": [dict(m) for m in granola_msgs],
        "batch_metadata": {
            "message_count": len(deduped),
            "granola_count": len(granola_msgs),
            "slack_raw": len([m for m in all_messages if m["channel"] == "slack"]),
            "telegram_raw": len([m for m in all_messages if m["channel"] == "telegram"]),
            "since": since.isoformat(),
        },
        "processing_errors": errors,
    }
