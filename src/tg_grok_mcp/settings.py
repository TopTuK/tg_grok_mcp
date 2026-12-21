from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+asyncpg://tg:tg@localhost:5432/tg_grok"
    public_base_url: str = "http://localhost:8000"
    public_hostname: str = "localhost"
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    settings_encryption_key: str = ""
    grok_webhook_url: str = ""
    grok_webhook_key: str = ""
    claim_timeout_seconds: int = Field(default=300, ge=30)
    wake_coalesce_seconds: float = Field(default=3.0, ge=0)
    register_telegram_webhook: bool = True
    mcp_resource_path: str = "/mcp"

    @property
    def sync_database_url(self) -> str:
        url = self.database_url
        if url.startswith("postgresql+asyncpg://"):
            return "postgresql+psycopg://" + url.removeprefix("postgresql+asyncpg://")
        return url

    @property
    def mcp_resource_url(self) -> str:
        return self.public_base_url.rstrip("/") + self.mcp_resource_path

    @property
    def telegram_webhook_url(self) -> str:
        return self.public_base_url.rstrip("/") + "/telegram/webhook"


@lru_cache
def get_settings() -> Settings:
    return Settings()
