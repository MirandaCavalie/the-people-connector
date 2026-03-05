"""Shared pytest fixtures for Nexus backend tests."""

import pytest
from unittest.mock import AsyncMock, MagicMock

from app.config import Settings


@pytest.fixture
def mock_settings() -> Settings:
    """Settings with test values — no real API keys needed."""
    return Settings(
        database_url="postgresql+asyncpg://nexus:nexus@localhost:5432/nexus_test",
        langgraph_db_url="postgresql://nexus:nexus@localhost:5432/nexus_test",
        anthropic_api_key="sk-ant-test",
        slack_bot_token="xoxb-test",
        slack_channels="C01TEST,C02TEST",
        telegram_bot_token="123:test",
        telegram_chat_ids="12345",
        environment="test",
    )


@pytest.fixture
def sample_slack_message() -> dict:
    return {
        "type": "message",
        "user": "U01ABC",
        "text": "Hey, just met with Sarah Chen from Sequoia — she's interested in leading our Series A!",
        "ts": "1741000000.000100",
    }


@pytest.fixture
def sample_telegram_update() -> dict:
    return {
        "update_id": 987654,
        "message": {
            "message_id": 42,
            "from": {
                "id": 12345,
                "first_name": "Alex",
                "last_name": "Founder",
                "username": "alexfounder",
            },
            "chat": {"id": 12345, "type": "private"},
            "date": 1741000000,
            "text": "Caught up with Marcus Lee today — he's ready to deploy $2M into climate tech deals.",
        },
    }


@pytest.fixture
def sample_granola_payload() -> dict:
    return {
        "title": "Intro Call: Nexus x Andreessen Horowitz",
        "date": "2026-03-04T14:00:00Z",
        "participants": "Miranda Founder, Ben Horowitz, Sonal Chokshi",
        "summary": "Discussed Series A potential. Ben excited about AI-powered CRM space. Sonal wants to see user metrics.",
        "action_items": [
            "Send deck to Ben by EOW",
            "Prepare user metrics slide",
            "Follow up with Sonal on podcast opportunity",
        ],
        "transcript_highlights": [
            "Ben: 'This is exactly the kind of tool VCs need'",
            "Miranda: 'We have 50 beta users, 80% weekly retention'",
        ],
    }
