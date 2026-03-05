from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Database
    # asyncpg URL for SQLAlchemy async engine
    database_url: str = "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"
    # psycopg3 URL for LangGraph PostgresSaver (no +asyncpg prefix)
    langgraph_db_url: str = "postgresql://nexus:nexus@localhost:5432/nexus"

    # Anthropic
    anthropic_api_key: str = ""

    # Tavily (Phase 2)
    tavily_api_key: str = ""

    # Slack
    slack_bot_token: str = ""
    slack_channels: str = ""  # Comma-separated channel IDs

    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_ids: str = ""  # Comma-separated chat IDs

    # Batch
    batch_interval_hours: int = 6

    # CORS
    frontend_url: str = "http://localhost:5173"

    # Environment
    environment: Literal["development", "production", "test"] = "development"

    @property
    def slack_channel_list(self) -> list[str]:
        return [c.strip() for c in self.slack_channels.split(",") if c.strip()]

    @property
    def telegram_chat_id_list(self) -> list[int]:
        return [int(c.strip()) for c in self.telegram_chat_ids.split(",") if c.strip()]

    @property
    def is_development(self) -> bool:
        return self.environment == "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
