from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Select, and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tg_grok_mcp.crypto import SecretBox, generate_token, hash_token, token_prefix
from tg_grok_mcp.db import session_scope
from tg_grok_mcp.models import AllowedUser, ApiToken, AppSetting, Chat, Message
from tg_grok_mcp.settings import Settings

GROK_WEBHOOK_URL_KEY = "grok_webhook_url"
GROK_WEBHOOK_KEY_KEY = "grok_webhook_key"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Store:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        secret_box: SecretBox | None = None,
    ) -> None:
        self._sessions = session_factory
        self._settings = settings
        self._secret_box = secret_box

    async def create_token(self, name: str) -> tuple[ApiToken, str]:
        raw = generate_token()
        token = ApiToken(name=name, token_hash=hash_token(raw), prefix=token_prefix(raw))
        async with session_scope(self._sessions) as session:
            session.add(token)
            await session.flush()
            await session.refresh(token)
            session.expunge(token)
        return token, raw

    async def list_tokens(self) -> list[ApiToken]:
        async with session_scope(self._sessions) as session:
            result = await session.scalars(select(ApiToken).order_by(ApiToken.created_at.desc()))
            tokens = list(result)
            for token in tokens:
                session.expunge(token)
            return tokens

    async def revoke_token(self, token_id: uuid.UUID) -> bool:
        async with session_scope(self._sessions) as session:
            token = await session.get(ApiToken, token_id)
            if token is None or token.revoked_at is not None:
                return False
            token.revoked_at = utcnow()
            return True

    async def token_is_valid(self, raw: str) -> ApiToken | None:
        digest = hash_token(raw)
        async with session_scope(self._sessions) as session:
            token = await session.scalar(
                select(ApiToken).where(
                    ApiToken.token_hash == digest,
                    ApiToken.revoked_at.is_(None),
                )
            )
            if token is not None:
                session.expunge(token)
            return token

    async def add_allowed_user(self, telegram_user_id: int, label: str | None) -> AllowedUser:
        async with session_scope(self._sessions) as session:
            user = await session.get(AllowedUser, telegram_user_id)
            if user is None:
                user = AllowedUser(telegram_user_id=telegram_user_id, label=label)
                session.add(user)
            else:
                user.label = label
            await session.flush()
            await session.refresh(user)
            session.expunge(user)
            return user

    async def list_allowed_users(self) -> list[AllowedUser]:
        async with session_scope(self._sessions) as session:
            result = await session.scalars(
                select(AllowedUser).order_by(AllowedUser.created_at.asc())
            )
            users = list(result)
            for user in users:
                session.expunge(user)
            return users

    async def remove_allowed_user(self, telegram_user_id: int) -> bool:
        async with session_scope(self._sessions) as session:
            user = await session.get(AllowedUser, telegram_user_id)
            if user is None:
                return False
            await session.delete(user)
            return True

    async def is_allowed(self, telegram_user_id: int) -> bool:
        async with session_scope(self._sessions) as session:
            user = await session.get(AllowedUser, telegram_user_id)
            return user is not None

    async def set_grok_webhook(self, url: str, key: str) -> None:
        if self._secret_box is None:
            raise ValueError("SETTINGS_ENCRYPTION_KEY is required to store the Grok webhook")
        encrypted_key = self._secret_box.encrypt(key)
        async with session_scope(self._sessions) as session:
            await self._upsert_setting(session, GROK_WEBHOOK_URL_KEY, url)
            await self._upsert_setting(session, GROK_WEBHOOK_KEY_KEY, encrypted_key)

    async def get_grok_webhook(self) -> tuple[str, str] | None:
        async with session_scope(self._sessions) as session:
            url = await session.get(AppSetting, GROK_WEBHOOK_URL_KEY)
            key = await session.get(AppSetting, GROK_WEBHOOK_KEY_KEY)
            if url and key and self._secret_box is not None:
                return url.value, self._secret_box.decrypt(key.value)
        if self._settings.grok_webhook_url and self._settings.grok_webhook_key:
            return self._settings.grok_webhook_url, self._settings.grok_webhook_key
        return None

    async def ingest_telegram_text(
        self,
        *,
        chat_id: int,
        user_id: int,
        telegram_message_id: int,
        text: str,
        allowed: bool,
        private: bool,
    ) -> tuple[Message, bool]:
        status = "pending" if allowed and private else "ignored"
        async with session_scope(self._sessions) as session:
            chat = await session.get(Chat, chat_id)
            now = utcnow()
            if chat is None:
                session.add(
                    Chat(telegram_chat_id=chat_id, telegram_user_id=user_id, updated_at=now)
                )
            else:
                chat.telegram_user_id = user_id
                chat.updated_at = now

            existing = await session.scalar(
                select(Message).where(
                    Message.chat_id == chat_id,
                    Message.telegram_message_id == telegram_message_id,
                    Message.direction == "in",
                )
            )
            if existing is not None:
                session.expunge(existing)
                return existing, False

            message = Message(
                chat_id=chat_id,
                direction="in",
                telegram_message_id=telegram_message_id,
                text=text,
                status=status,
            )
            session.add(message)
            await session.flush()
            await session.refresh(message)
            session.expunge(message)
            return message, True

    async def list_pending_messages(self, limit: int = 20) -> list[dict]:
        cutoff = utcnow() - timedelta(seconds=self._settings.claim_timeout_seconds)
        async with session_scope(self._sessions) as session:
            rows = await session.scalars(self._pending_query(cutoff).limit(limit))
            return [self._message_dict(row) for row in rows]

    async def claim_messages(self, limit: int = 20, message_ids: list[int] | None = None) -> list[dict]:
        cutoff = utcnow() - timedelta(seconds=self._settings.claim_timeout_seconds)
        now = utcnow()
        async with session_scope(self._sessions) as session:
            query = self._pending_query(cutoff).limit(limit)
            if message_ids:
                query = query.where(Message.id.in_(message_ids))
            rows = list(await session.scalars(query.with_for_update(skip_locked=True)))
            claimed: list[dict] = []
            for row in rows:
                row.status = "claimed"
                row.claimed_at = now
                claimed.append(self._message_dict(row))
            return claimed

    async def get_conversation(self, chat_id: int, limit: int = 20) -> list[dict]:
        async with session_scope(self._sessions) as session:
            rows = list(
                await session.scalars(
                    select(Message)
                    .where(Message.chat_id == chat_id, Message.status != "ignored")
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(limit)
                )
            )
            rows.reverse()
            return [self._message_dict(row) for row in rows]

    async def mark_replied(
        self,
        *,
        chat_id: int,
        message_ids: list[int],
        reply_text: str,
        telegram_message_id: int | None,
    ) -> None:
        async with session_scope(self._sessions) as session:
            if message_ids:
                await session.execute(
                    update(Message)
                    .where(
                        Message.id.in_(message_ids),
                        Message.chat_id == chat_id,
                        Message.direction == "in",
                    )
                    .values(status="replied", claimed_at=None)
                )
            session.add(
                Message(
                    chat_id=chat_id,
                    direction="out",
                    telegram_message_id=telegram_message_id,
                    text=reply_text,
                    status="replied",
                )
            )
            chat = await session.get(Chat, chat_id)
            if chat is not None:
                chat.updated_at = utcnow()

    async def release_messages(self, message_ids: list[int]) -> int:
        if not message_ids:
            return 0
        async with session_scope(self._sessions) as session:
            result = await session.execute(
                update(Message)
                .where(Message.id.in_(message_ids), Message.status == "claimed")
                .values(status="pending", claimed_at=None)
            )
            return result.rowcount or 0

    async def get_claimed_messages(self, message_ids: list[int]) -> list[Message]:
        if not message_ids:
            return []
        async with session_scope(self._sessions) as session:
            rows = list(
                await session.scalars(select(Message).where(Message.id.in_(message_ids)))
            )
            for row in rows:
                session.expunge(row)
            return rows

    async def ensure_allowlisted_chat(self, chat_id: int) -> bool:
        """Return True when chat_id belongs to an allowlisted user, creating the chat if needed."""
        async with session_scope(self._sessions) as session:
            chat = await session.get(Chat, chat_id)
            if chat is None:
                user = await session.get(AllowedUser, chat_id)
                if user is None:
                    return False
                session.add(
                    Chat(
                        telegram_chat_id=chat_id,
                        telegram_user_id=chat_id,
                        updated_at=utcnow(),
                    )
                )
                return True
            user = await session.get(AllowedUser, chat.telegram_user_id)
            return user is not None

    def _pending_query(self, cutoff: datetime) -> Select[tuple[Message]]:
        return (
            select(Message)
            .where(
                Message.direction == "in",
                or_(
                    Message.status == "pending",
                    and_(Message.status == "claimed", Message.claimed_at.is_not(None), Message.claimed_at < cutoff),
                ),
            )
            .order_by(Message.created_at.asc(), Message.id.asc())
        )

    @staticmethod
    def _message_dict(message: Message) -> dict:
        return {
            "id": message.id,
            "chat_id": message.chat_id,
            "direction": message.direction,
            "telegram_message_id": message.telegram_message_id,
            "text": message.text,
            "status": message.status,
            "created_at": message.created_at.isoformat() if message.created_at else None,
        }

    @staticmethod
    async def _upsert_setting(session: AsyncSession, key: str, value: str) -> None:
        stmt = insert(AppSetting).values(key=key, value=value)
        stmt = stmt.on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
        await session.execute(stmt)
