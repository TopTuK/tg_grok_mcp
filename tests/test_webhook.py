from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from starlette.testclient import TestClient

from tg_grok_mcp.app import create_app
from tg_grok_mcp.settings import Settings
from tg_grok_mcp.store import Store
from tg_grok_mcp.wake import WakeService


class RecordingWake(WakeService):
    def __init__(self) -> None:
        super().__init__(self._missing, coalesce_seconds=0)
        self.payloads: list[dict] = []

    async def _missing(self) -> None:
        return None

    def request_wake(self, payload: dict) -> None:
        self.payloads.append(payload)


@asynccontextmanager
async def _async_client(
    settings: Settings, store: Store, wake: RecordingWake
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, store=store, wake=wake)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


def test_webhook_rejects_bad_secret(settings: Settings, store: Store) -> None:
    wake = RecordingWake()
    app = create_app(settings, store=store, wake=wake)
    with TestClient(app) as client:
        response = client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret-value"},
            json={"message": {"message_id": 1, "text": "hi", "chat": {"id": 1, "type": "private"}, "from": {"id": 1}}},
        )
    assert response.status_code == 401
    assert wake.payloads == []


async def test_allowlisted_message_wakes_grok(settings: Settings, store: Store) -> None:
    await store.add_allowed_user(55, "owner")
    wake = RecordingWake()
    async with _async_client(settings, store, wake) as client:
        response = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": settings.telegram_webhook_secret},
            json={
                "message": {
                    "message_id": 3,
                    "text": "hello grok",
                    "chat": {"id": 55, "type": "private"},
                    "from": {"id": 55},
                }
            },
        )
    assert response.status_code == 200
    pending = await store.list_pending_messages()
    assert len(pending) == 1
    assert pending[0]["text"] == "hello grok"
    assert len(wake.payloads) == 1
    assert wake.payloads[0]["chat_id"] == 55


async def test_unknown_user_does_not_wake(settings: Settings, store: Store) -> None:
    wake = RecordingWake()
    async with _async_client(settings, store, wake) as client:
        response = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": settings.telegram_webhook_secret},
            json={
                "message": {
                    "message_id": 4,
                    "text": "spam",
                    "chat": {"id": 77, "type": "private"},
                    "from": {"id": 77},
                }
            },
        )
    assert response.status_code == 200
    assert await store.list_pending_messages() == []
    assert wake.payloads == []


def test_mcp_requires_bearer_token(settings: Settings, store: Store) -> None:
    wake = RecordingWake()
    app = create_app(settings, store=store, wake=wake)
    with TestClient(app) as client:
        response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert response.status_code == 401
