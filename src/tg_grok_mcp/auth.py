from mcp.server.auth.provider import AccessToken, TokenVerifier

from tg_grok_mcp.store import Store


class DatabaseTokenVerifier(TokenVerifier):
    def __init__(self, store: Store) -> None:
        self._store = store

    async def verify_token(self, token: str) -> AccessToken | None:
        record = await self._store.token_is_valid(token)
        if record is None:
            return None
        return AccessToken(
            token=token,
            client_id=str(record.id),
            scopes=["telegram"],
            subject=record.name,
        )
