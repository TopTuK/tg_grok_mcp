import os
from collections.abc import AsyncIterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import text

from tg_grok_mcp.crypto import SecretBox
from tg_grok_mcp.db import create_engine, create_session_factory
from tg_grok_mcp.settings import Settings, get_settings
from tg_grok_mcp.store import Store

TEST_DB = "tg_grok_test"
ADMIN_URL = os.environ.get(
    "TEST_POSTGRES_ADMIN_URL",
    "postgresql://tg:tg@127.0.0.1:5432/postgres",
)
ASYNC_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+asyncpg://tg:tg@127.0.0.1:5432/{TEST_DB}",
)


def _ensure_database() -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            (TEST_DB,),
        ).fetchone()
        if exists is None:
            conn.execute(f'CREATE DATABASE "{TEST_DB}"')


@pytest.fixture(scope="session")
def settings() -> Settings:
    os.environ["DATABASE_URL"] = ASYNC_URL
    os.environ["PUBLIC_BASE_URL"] = "http://localhost:8000"
    os.environ["PUBLIC_HOSTNAME"] = "localhost"
    os.environ["TELEGRAM_BOT_TOKEN"] = "123:test-token"
    os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test-webhook-secret"
    os.environ["SETTINGS_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    os.environ["REGISTER_TELEGRAM_WEBHOOK"] = "false"
    get_settings.cache_clear()
    return Settings(
        database_url=ASYNC_URL,
        public_base_url="http://localhost:8000",
        public_hostname="localhost",
        telegram_bot_token="123:test-token",
        telegram_webhook_secret="test-webhook-secret",
        settings_encryption_key=os.environ["SETTINGS_ENCRYPTION_KEY"],
        register_telegram_webhook=False,
        wake_coalesce_seconds=0.05,
        claim_timeout_seconds=30,
    )


@pytest.fixture(scope="session", autouse=True)
def migrated_database(settings: Settings) -> None:
    _ensure_database()
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")


@pytest.fixture
async def store(settings: Settings) -> AsyncIterator[Store]:
    engine = create_engine(settings.database_url)
    factory = create_session_factory(engine)
    db = Store(factory, settings, SecretBox(settings.settings_encryption_key))
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE messages, chats, allowed_users, api_tokens, app_settings "
                "RESTART IDENTITY CASCADE"
            )
        )
    try:
        yield db
    finally:
        await engine.dispose()
