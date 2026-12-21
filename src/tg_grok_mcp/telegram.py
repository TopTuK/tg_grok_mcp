from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, bot_token: str, http: httpx.AsyncClient | None = None) -> None:
        self._token = bot_token
        self._http = http
        self._owns_http = http is None

    async def aclose(self) -> None:
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    async def send_message(self, chat_id: int, text: str) -> int:
        payload = await self._call("sendMessage", {"chat_id": chat_id, "text": text})
        message_id = payload.get("message_id")
        if not isinstance(message_id, int):
            raise TelegramError("Telegram sendMessage did not return a message id")
        return message_id

    async def set_webhook(self, url: str, secret: str) -> None:
        await self._call(
            "setWebhook",
            {
                "url": url,
                "secret_token": secret,
                "allowed_updates": ["message"],
                "drop_pending_updates": False,
            },
        )

    async def _call(self, method: str, body: dict) -> dict:
        if not self._token:
            raise TelegramError("TELEGRAM_BOT_TOKEN is not configured")
        client = await self._client()
        response = await client.post(
            f"https://api.telegram.org/bot{self._token}/{method}",
            json=body,
            timeout=20,
        )
        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramError(f"Telegram {method} returned non-JSON") from exc
        if response.status_code >= 400 or not data.get("ok"):
            description = data.get("description", response.text)
            logger.warning("Telegram %s failed: %s", method, description)
            raise TelegramError(f"Telegram {method} failed: {description}")
        result = data.get("result")
        return result if isinstance(result, dict) else {}

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient()
        return self._http
