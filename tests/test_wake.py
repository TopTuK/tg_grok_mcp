import asyncio

import httpx

from tg_grok_mcp.wake import WakeService


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def post(self, url: str, headers: dict, json: dict, timeout: float) -> FakeResponse:
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return FakeResponse(200)

    async def aclose(self) -> None:
        return None


async def test_wake_coalesces_burst() -> None:
    http = FakeHttp()

    async def load() -> tuple[str, str]:
        return "https://grok.example/hook", "secret-key"

    wake = WakeService(load, coalesce_seconds=0.05, http=http, retry_delays=())  # type: ignore[arg-type]
    wake.request_wake({"message_id": 1})
    wake.request_wake({"message_id": 2})
    await asyncio.sleep(0.2)
    await wake.aclose()

    assert len(http.calls) == 1
    assert http.calls[0]["json"]["message_id"] == 2
    assert http.calls[0]["headers"]["Authorization"] == "Bearer secret-key"


async def test_wake_skips_when_unconfigured() -> None:
    http = FakeHttp()

    async def load() -> None:
        return None

    wake = WakeService(load, coalesce_seconds=0.01, http=http, retry_delays=())  # type: ignore[arg-type]
    wake.request_wake({"message_id": 1})
    await asyncio.sleep(0.05)
    await wake.aclose()
    assert http.calls == []


def test_httpx_is_available() -> None:
    assert httpx.__version__
