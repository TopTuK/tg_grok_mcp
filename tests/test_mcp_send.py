import json

import httpx

from tg_grok_mcp.app import create_app
from tg_grok_mcp.settings import Settings
from tg_grok_mcp.store import Store
from tg_grok_mcp.telegram import TelegramError
from tests.test_mcp_auth import _rpc_payload
from tests.test_webhook import RecordingWake


class FakeTelegram:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[tuple[int, str]] = []
        self._next_id = 100
        self._fail = fail

    async def send_message(self, chat_id: int, text: str) -> int:
        if self._fail:
            raise TelegramError("Telegram sendMessage failed: boom")
        self.sent.append((chat_id, text))
        self._next_id += 1
        return self._next_id

    async def set_webhook(self, url: str, secret: str) -> None:
        return None

    async def aclose(self) -> None:
        return None


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }


async def _call_tool(
    client: httpx.AsyncClient,
    token: str,
    name: str,
    arguments: dict,
    rpc_id: int = 2,
) -> dict:
    response = await client.post(
        "/mcp",
        headers=_headers(token),
        json={
            "jsonrpc": "2.0",
            "id": rpc_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert response.status_code == 200
    return _rpc_payload(response)


def _tool_text(payload: dict) -> str:
    result = payload["result"]
    content = result.get("content") or []
    if content:
        return content[0].get("text", "")
    return json.dumps(result)


def _tool_failed(payload: dict) -> bool:
    if "error" in payload:
        return True
    result = payload.get("result") or {}
    return bool(result.get("isError") or result.get("is_error"))


async def test_send_telegram_reply_accepts_empty_message_ids(
    settings: Settings, store: Store
) -> None:
    await store.add_allowed_user(42, "owner")
    await store.ingest_telegram_text(
        chat_id=42,
        user_id=42,
        telegram_message_id=1,
        text="hello",
        allowed=True,
        private=True,
    )
    _record, raw = await store.create_token("grok-bot")
    telegram = FakeTelegram()
    app = create_app(settings, store=store, telegram=telegram, wake=RecordingWake())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = await _call_tool(
                client,
                raw,
                "send_telegram_reply",
                {"chat_id": 42, "text": "daily report", "message_ids": []},
            )
    assert not _tool_failed(payload), payload
    assert telegram.sent == [(42, "daily report")]
    history = await store.get_conversation(42)
    assert [item["text"] for item in history] == ["hello", "daily report"]
    pending = await store.list_pending_messages()
    assert [item["text"] for item in pending] == ["hello"]


async def test_send_telegram_message_creates_allowlisted_chat(
    settings: Settings, store: Store
) -> None:
    await store.add_allowed_user(42, "owner")
    _record, raw = await store.create_token("grok-bot")
    telegram = FakeTelegram()
    app = create_app(settings, store=store, telegram=telegram, wake=RecordingWake())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = await _call_tool(
                client,
                raw,
                "send_telegram_message",
                {"chat_id": 42, "text": "proactive ping"},
            )
    assert not _tool_failed(payload), payload
    assert telegram.sent == [(42, "proactive ping")]
    history = await store.get_conversation(42)
    assert [item["text"] for item in history] == ["proactive ping"]
    assert history[0]["direction"] == "out"


async def test_proactive_send_rejects_unknown_chat(settings: Settings, store: Store) -> None:
    await store.add_allowed_user(42, "owner")
    _record, raw = await store.create_token("grok-bot")
    telegram = FakeTelegram()
    app = create_app(settings, store=store, telegram=telegram, wake=RecordingWake())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = await _call_tool(
                client,
                raw,
                "send_telegram_reply",
                {"chat_id": 99, "text": "nope", "message_ids": []},
            )
    assert _tool_failed(payload)
    assert "allowlisted" in _tool_text(payload)
    assert telegram.sent == []


async def test_proactive_send_rejects_removed_allowlist_user(
    settings: Settings, store: Store
) -> None:
    await store.add_allowed_user(42, "owner")
    await store.ingest_telegram_text(
        chat_id=42,
        user_id=42,
        telegram_message_id=1,
        text="hello",
        allowed=True,
        private=True,
    )
    await store.remove_allowed_user(42)
    _record, raw = await store.create_token("grok-bot")
    telegram = FakeTelegram()
    app = create_app(settings, store=store, telegram=telegram, wake=RecordingWake())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = await _call_tool(
                client,
                raw,
                "send_telegram_message",
                {"chat_id": 42, "text": "still here?"},
            )
    assert _tool_failed(payload)
    assert telegram.sent == []


async def test_claimed_reply_still_requires_claimed_messages(
    settings: Settings, store: Store
) -> None:
    await store.add_allowed_user(42, "owner")
    first, _ = await store.ingest_telegram_text(
        chat_id=42,
        user_id=42,
        telegram_message_id=7,
        text="ping",
        allowed=True,
        private=True,
    )
    claimed = await store.claim_messages(message_ids=[first.id])
    _record, raw = await store.create_token("grok-bot")
    telegram = FakeTelegram()
    app = create_app(settings, store=store, telegram=telegram, wake=RecordingWake())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = await _call_tool(
                client,
                raw,
                "send_telegram_reply",
                {"chat_id": 42, "text": "pong", "message_ids": [first.id]},
            )
    assert not _tool_failed(payload), payload
    assert telegram.sent == [(42, "pong")]
    history = await store.get_conversation(42)
    assert [item["text"] for item in history] == ["ping", "pong"]
    assert history[0]["status"] == "replied"
    assert claimed[0]["id"] == first.id
    assert await store.list_pending_messages() == []


async def test_reply_releases_claimed_messages_when_telegram_fails(
    settings: Settings, store: Store
) -> None:
    await store.add_allowed_user(42, "owner")
    first, _ = await store.ingest_telegram_text(
        chat_id=42,
        user_id=42,
        telegram_message_id=7,
        text="ping",
        allowed=True,
        private=True,
    )
    await store.claim_messages(message_ids=[first.id])
    _record, raw = await store.create_token("grok-bot")
    telegram = FakeTelegram(fail=True)
    app = create_app(settings, store=store, telegram=telegram, wake=RecordingWake())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            payload = await _call_tool(
                client,
                raw,
                "send_telegram_reply",
                {"chat_id": 42, "text": "pong", "message_ids": [first.id]},
            )
    assert _tool_failed(payload)
    pending = await store.list_pending_messages()
    assert [item["id"] for item in pending] == [first.id]
