from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

import typer

from tg_grok_mcp.crypto import SecretBox
from tg_grok_mcp.db import create_engine, create_session_factory
from tg_grok_mcp.settings import get_settings
from tg_grok_mcp.store import Store
from tg_grok_mcp.telegram import TelegramClient

app = typer.Typer(help="Manage the Telegram Grok MCP server.", no_args_is_help=True)
token_app = typer.Typer(help="Create, list, and revoke MCP bearer tokens.")
allowlist_app = typer.Typer(help="Manage Telegram users allowed to chat.")
webhook_app = typer.Typer(help="Store the Grok Bot routine webhook.")
telegram_app = typer.Typer(help="Telegram bot webhook commands.")
app.add_typer(token_app, name="token")
app.add_typer(allowlist_app, name="allowlist")
app.add_typer(webhook_app, name="grok-webhook")
app.add_typer(telegram_app, name="telegram")

T = TypeVar("T")


def _run(factory: Callable[[Store], Awaitable[T]]) -> T:
    async def runner() -> T:
        settings = get_settings()
        engine = create_engine(settings.database_url)
        secret_box = SecretBox(settings.settings_encryption_key) if settings.settings_encryption_key else None
        store = Store(create_session_factory(engine), settings, secret_box)
        try:
            return await factory(store)
        finally:
            await engine.dispose()

    return asyncio.run(runner())


@token_app.command("create")
def token_create(name: str = typer.Option(..., "--name", help="Label for this token.")) -> None:
    token, raw = _run(lambda store: store.create_token(name))
    typer.echo(f"id: {token.id}")
    typer.echo(f"name: {token.name}")
    typer.echo(f"token: {raw}")
    typer.echo("Copy the token now. It is stored only as a hash.")


@token_app.command("list")
def token_list() -> None:
    tokens = _run(lambda store: store.list_tokens())
    if not tokens:
        typer.echo("No tokens.")
        return
    for token in tokens:
        state = "revoked" if token.revoked_at else "active"
        typer.echo(f"{token.id}  {token.prefix}...  {token.name}  {state}")


@token_app.command("revoke")
def token_revoke(token_id: str = typer.Argument(..., help="Token id from token list.")) -> None:
    try:
        parsed = uuid.UUID(token_id)
    except ValueError as exc:
        raise typer.BadParameter("token id must be a UUID") from exc
    revoked = _run(lambda store: store.revoke_token(parsed))
    if not revoked:
        raise typer.Exit(code=1)
    typer.echo("revoked")


@allowlist_app.command("add")
def allowlist_add(
    telegram_user_id: int = typer.Argument(..., help="Numeric Telegram user id."),
    label: str | None = typer.Option(None, "--label"),
) -> None:
    user = _run(lambda store: store.add_allowed_user(telegram_user_id, label))
    typer.echo(f"allowed {user.telegram_user_id} {user.label or ''}".rstrip())


@allowlist_app.command("list")
def allowlist_list() -> None:
    users = _run(lambda store: store.list_allowed_users())
    if not users:
        typer.echo("Allowlist is empty.")
        return
    for user in users:
        typer.echo(f"{user.telegram_user_id}  {user.label or ''}".rstrip())


@allowlist_app.command("remove")
def allowlist_remove(telegram_user_id: int = typer.Argument(...)) -> None:
    removed = _run(lambda store: store.remove_allowed_user(telegram_user_id))
    if not removed:
        raise typer.Exit(code=1)
    typer.echo("removed")


@webhook_app.command("set")
def grok_webhook_set(
    url: str = typer.Option(..., "--url", help="Routine webhook URL from Grok Bot."),
    key: str = typer.Option(..., "--key", help="Routine webhook key from Grok Bot."),
) -> None:
    _run(lambda store: store.set_grok_webhook(url, key))
    typer.echo("Grok routine webhook saved.")


@telegram_app.command("set-webhook")
def telegram_set_webhook() -> None:
    async def register(_store: Store) -> None:
        settings = get_settings()
        client = TelegramClient(settings.telegram_bot_token)
        try:
            await client.set_webhook(settings.telegram_webhook_url, settings.telegram_webhook_secret)
        finally:
            await client.aclose()

    _run(register)
    typer.echo("Telegram webhook registered.")


if __name__ == "__main__":
    app()
