from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)

WebhookLoader = Callable[[], Awaitable[tuple[str, str] | None]]


class WakeService:
    def __init__(
        self,
        load_webhook: WebhookLoader,
        *,
        coalesce_seconds: float = 3.0,
        http: httpx.AsyncClient | None = None,
        retry_delays: tuple[float, ...] = (5.0, 15.0, 30.0),
    ) -> None:
        self._load_webhook = load_webhook
        self._coalesce_seconds = coalesce_seconds
        self._http = http
        self._owns_http = http is None
        self._retry_delays = retry_delays
        self._task: asyncio.Task[None] | None = None
        self._latest_payload: dict | None = None
        self.post_count = 0

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    def request_wake(self, payload: dict) -> None:
        self._latest_payload = payload
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="grok-wake")

    async def _run(self) -> None:
        await asyncio.sleep(self._coalesce_seconds)
        payload = self._latest_payload or {}
        webhook = await self._load_webhook()
        if webhook is None:
            logger.warning("Skipping Grok wake because the routine webhook is not configured")
            return
        url, key = webhook
        delays = (0.0, *self._retry_delays)
        for attempt, delay in enumerate(delays, start=1):
            if delay:
                await asyncio.sleep(delay)
            try:
                status = await self._post(url, key, payload)
            except Exception:
                logger.exception("Grok routine webhook request failed on attempt %s", attempt)
                continue
            if status == 200:
                logger.info("Grok routine webhook accepted the wake")
                return
            logger.warning("Grok routine webhook returned HTTP %s on attempt %s", status, attempt)
        logger.error("Grok routine webhook did not accept the wake")

    async def _post(self, url: str, key: str, payload: dict) -> int:
        client = await self._client()
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=15,
        )
        self.post_count += 1
        return response.status_code

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient()
        return self._http
