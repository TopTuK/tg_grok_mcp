from tg_grok_mcp.store import Store


async def test_unknown_user_is_ignored_and_not_pending(store: Store) -> None:
    message, created = await store.ingest_telegram_text(
        chat_id=10,
        user_id=99,
        telegram_message_id=1,
        text="hello",
        allowed=False,
        private=True,
    )
    assert created is True
    assert message.status == "ignored"
    assert await store.list_pending_messages() == []


async def test_claim_reply_and_release_flow(store: Store) -> None:
    await store.add_allowed_user(42, "owner")
    first, _ = await store.ingest_telegram_text(
        chat_id=42,
        user_id=42,
        telegram_message_id=7,
        text="ping",
        allowed=True,
        private=True,
    )
    pending = await store.list_pending_messages()
    assert [item["id"] for item in pending] == [first.id]

    claimed = await store.claim_messages()
    assert [item["id"] for item in claimed] == [first.id]
    assert await store.list_pending_messages() == []

    released = await store.release_messages([first.id])
    assert released == 1
    pending = await store.list_pending_messages()
    assert [item["id"] for item in pending] == [first.id]

    claimed = await store.claim_messages(message_ids=[first.id])
    await store.mark_replied(
        chat_id=42,
        message_ids=[first.id],
        reply_text="pong",
        telegram_message_id=8,
    )
    history = await store.get_conversation(42)
    assert [item["text"] for item in history] == ["ping", "pong"]
    assert history[0]["status"] == "replied"
    assert await store.list_pending_messages() == []
    assert claimed[0]["chat_id"] == 42


async def test_ensure_allowlisted_chat(store: Store) -> None:
    assert await store.ensure_allowlisted_chat(42) is False
    await store.add_allowed_user(42, "owner")
    assert await store.ensure_allowlisted_chat(42) is True
    await store.ingest_telegram_text(
        chat_id=42,
        user_id=42,
        telegram_message_id=1,
        text="hello",
        allowed=True,
        private=True,
    )
    assert await store.ensure_allowlisted_chat(42) is True
    await store.remove_allowed_user(42)
    assert await store.ensure_allowlisted_chat(42) is False
