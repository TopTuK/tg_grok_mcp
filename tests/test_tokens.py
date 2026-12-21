from tg_grok_mcp.auth import DatabaseTokenVerifier
from tg_grok_mcp.crypto import hash_token
from tg_grok_mcp.store import Store


def test_hash_token_is_stable_and_hex() -> None:
    digest = hash_token("tgm_example")
    assert digest == hash_token("tgm_example")
    assert digest != hash_token("tgm_other")
    assert len(digest) == 64


async def test_token_accept_and_reject(store: Store) -> None:
    record, raw = await store.create_token("grok-bot")
    verifier = DatabaseTokenVerifier(store)

    accepted = await verifier.verify_token(raw)
    assert accepted is not None
    assert accepted.client_id == str(record.id)
    assert accepted.scopes == ["telegram"]

    assert await verifier.verify_token("tgm_wrong") is None

    assert await store.revoke_token(record.id) is True
    assert await verifier.verify_token(raw) is None
