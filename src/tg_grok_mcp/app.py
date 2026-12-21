from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from mcp.server.transport_security import TransportSecuritySettings

from tg_grok_mcp.crypto import SecretBox
from tg_grok_mcp.db import create_engine, create_session_factory
from tg_grok_mcp.mcp_app import build_mcp_server
from tg_grok_mcp.settings import Settings, get_settings
from tg_grok_mcp.store import Store
from tg_grok_mcp.telegram import TelegramClient, TelegramError
from tg_grok_mcp.wake import WakeService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    store: Store | None = None,
    telegram: TelegramClient | None = None,
    wake: WakeService | None = None,
) -> Starlette:
    settings = settings or get_settings()
    engine = None if store is not None else create_engine(settings.database_url)
    session_factory = None if engine is None else create_session_factory(engine)
    secret_box = _secret_box(settings)
    store = store or Store(session_factory, settings, secret_box)
    telegram = telegram or TelegramClient(settings.telegram_bot_token)
    wake = wake or WakeService(
        store.get_grok_webhook,
        coalesce_seconds=settings.wake_coalesce_seconds,
    )
    mcp = build_mcp_server(settings, store, telegram)
    mcp_http = mcp.streamable_http_app(
        transport_security=_transport_security(settings),
        stateless_http=True,
    )

    async def healthz(_request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def telegram_webhook(request: Request) -> Response:
        expected = settings.telegram_webhook_secret
        provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if (
            not expected
            or len(provided) != len(expected)
            or not secrets.compare_digest(provided, expected)
        ):
            return JSONResponse({"ok": False}, status_code=401)

        try:
            update = await request.json()
        except Exception:
            return JSONResponse({"ok": False}, status_code=400)

        await _handle_telegram_update(update, store, wake)
        return JSONResponse({"ok": True})

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        if (
            settings.register_telegram_webhook
            and settings.telegram_bot_token
            and settings.telegram_webhook_secret
            and settings.public_base_url.startswith("https://")
        ):
            try:
                await telegram.set_webhook(
                    settings.telegram_webhook_url,
                    settings.telegram_webhook_secret,
                )
                logger.info("Telegram webhook registered")
            except TelegramError:
                logger.exception("Failed to register Telegram webhook")
        async with mcp.session_manager.run():
            yield
        await wake.aclose()
        await telegram.aclose()
        if engine is not None:
            await engine.dispose()

    app = Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/telegram/webhook", telegram_webhook, methods=["POST"]),
            Mount("/", app=mcp_http),
        ],
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.wake = wake
    app.state.mcp = mcp
    return app


async def _handle_telegram_update(update: dict, store: Store, wake: WakeService) -> None:
    message = update.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    text = message.get("text")
    chat_id = chat.get("id")
    user_id = sender.get("id")
    telegram_message_id = message.get("message_id")
    if not isinstance(chat_id, int) or not isinstance(user_id, int):
        return
    if not isinstance(telegram_message_id, int) or not isinstance(text, str) or not text.strip():
        return

    private = chat.get("type") == "private"
    allowed = private and await store.is_allowed(user_id)
    stored, created = await store.ingest_telegram_text(
        chat_id=chat_id,
        user_id=user_id,
        telegram_message_id=telegram_message_id,
        text=text,
        allowed=allowed,
        private=private,
    )
    if created and stored.status == "pending":
        preview = text.strip()
        if len(preview) > 180:
            preview = preview[:177] + "..."
        wake.request_wake(
            {
                "event": "telegram.message",
                "chat_id": chat_id,
                "message_id": stored.id,
                "preview": preview,
            }
        )


def _secret_box(settings: Settings) -> SecretBox | None:
    if not settings.settings_encryption_key:
        return None
    return SecretBox(settings.settings_encryption_key)


def _transport_security(settings: Settings) -> TransportSecuritySettings:
    hostname = settings.public_hostname
    allowed_hosts = [
        hostname,
        f"{hostname}:*",
        "localhost",
        "localhost:*",
        "127.0.0.1",
        "127.0.0.1:*",
        "testserver",
        "app",
        "app:*",
    ]
    origins = []
    if settings.public_base_url.startswith("http"):
        origins.append(settings.public_base_url.rstrip("/"))
    return TransportSecuritySettings(
        allowed_hosts=allowed_hosts,
        allowed_origins=origins or ["http://localhost:8000"],
    )


# Imported by uvicorn. Tests should call create_app() with explicit settings.
app = create_app()
