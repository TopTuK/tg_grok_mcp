import json

import httpx

from tg_grok_mcp.app import create_app
from tg_grok_mcp.settings import Settings
from tg_grok_mcp.store import Store
from tests.test_webhook import RecordingWake


def _rpc_payload(response: httpx.Response) -> dict:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in response.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line.removeprefix("data:").strip())
        raise AssertionError(f"No SSE data in response: {response.text}")
    return response.json()


async def test_mcp_lists_tools_with_valid_token(settings: Settings, store: Store) -> None:
    _record, raw = await store.create_token("grok-bot")
    wake = RecordingWake()
    app = create_app(settings, store=store, wake=wake)
    headers = {
        "Authorization": f"Bearer {raw}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            listed = await client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
    assert listed.status_code == 200
    payload = _rpc_payload(listed)
    names = {tool["name"] for tool in payload["result"]["tools"]}
    assert names == {
        "list_pending_messages",
        "claim_messages",
        "get_conversation",
        "send_telegram_reply",
        "send_telegram_message",
        "release_messages",
    }
