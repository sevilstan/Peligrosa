"""Starting ready-made scenes and deciding which scene replies are free.

Two phases, switched by the operator in the admin panel:
- free period (mode "free", up to and including free_until): every user gets
  `daily_free` scene replies per day;
- paid: every user gets `paid_free` replies once per scene.
After that a reply is charged like any group message (credits/subscription).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSetting, Character, Conversation, CreditTransaction, Message, User
from app.services.chat_session_service import ChatContext, ChatSessionService
from app.services.scenes import Scene

MAX_LIMIT = 1000


@dataclass(frozen=True)
class SceneSettings:
    mode: str = "free"  # "free" or "paid"
    free_until: date | None = date(2027, 1, 31)  # None: free until switched off
    daily_free: int = 15
    paid_free: int = 5

    def is_free_period(self, today: date) -> bool:
        return self.mode == "free" and (self.free_until is None or today <= self.free_until)


async def load_scene_settings(session: AsyncSession) -> SceneSettings:
    rows = dict((await session.execute(select(AppSetting.key, AppSetting.value))).all())
    default = SceneSettings()
    until = rows.get("scene_free_until")
    return SceneSettings(
        mode=rows.get("scene_mode", default.mode),
        free_until=default.free_until if until is None else (date.fromisoformat(until) if until else None),
        daily_free=int(rows.get("scene_daily_free", default.daily_free)),
        paid_free=int(rows.get("scene_paid_free", default.paid_free)),
    )


async def save_scene_settings(session: AsyncSession, mode: str, free_until: str, daily_free: str, paid_free: str) -> None:
    """Validate and store what the admin form sent. Raises ValueError."""
    if mode not in ("free", "paid"):
        raise ValueError("mode")
    until = date.fromisoformat(free_until).isoformat() if free_until else ""
    numbers = [int(daily_free), int(paid_free)]
    if not all(0 <= n <= MAX_LIMIT for n in numbers):
        raise ValueError("limit")
    for key, value in (
        ("scene_mode", mode),
        ("scene_free_until", until),
        ("scene_daily_free", str(numbers[0])),
        ("scene_paid_free", str(numbers[1])),
    ):
        await session.merge(AppSetting(key=key, value=value))
    await session.commit()


class SceneService:
    def __init__(self, session: AsyncSession, timezone_name: str = "Europe/Istanbul", clock=None):
        self.session = session
        self.tz = ZoneInfo(timezone_name)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    async def start(self, user_id, scene: Scene, language: str | None) -> tuple[ChatContext, list[tuple[str, str]]]:
        """Open the user's chat for this scene. A new one is created with its
        opening lines, returned as (character name, text); an existing one is
        just resumed (no lines). No credits are charged.

        Raises ChatNotAvailableError / InvalidGroupError.
        """
        chats = ChatSessionService(self.session)
        existing = (
            await self.session.execute(
                select(Conversation.id)
                .where(Conversation.user_id == user_id, Conversation.scene == scene.slug)
                .order_by(Conversation.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return await chats.switch_to(user_id, existing), []

        context = await chats.create_group(user_id, scene.characters)
        conversation = await self.session.get(Conversation, context.conversation_id)
        conversation.scene = scene.slug
        conversation.title = scene.text(scene.title, language)
        rows = (
            await self.session.execute(select(Character).where(Character.slug.in_(scene.characters)))
        ).scalars().all()
        by_slug = {c.slug: c for c in rows}
        names = {c.slug: c.name for c in context.characters}
        lines = []
        now = self._clock()
        for index, (slug, values) in enumerate(scene.openings):
            text = scene.text(values, language)
            self.session.add(
                Message(
                    conversation_id=conversation.id,
                    sender_type="character",
                    sender_character_id=by_slug[slug].id,
                    content=text,
                    message_type="text",
                    created_at=now + timedelta(microseconds=index),  # keeps their order
                )
            )
            lines.append((names[slug], text))
        await self.session.commit()
        return await chats.switch_to(user_id, conversation.id), lines

    async def scene_of(self, user_id, conversation_id) -> str | None:
        return (
            await self.session.execute(
                select(Conversation.scene).where(
                    Conversation.id == conversation_id, Conversation.user_id == user_id
                )
            )
        ).scalar_one_or_none()

    async def is_free_period(self) -> bool:
        rules = await load_scene_settings(self.session)
        return rules.is_free_period(self._clock().astimezone(self.tz).date())

    async def take_free_reply(self, user_id, scene: str, conversation_id) -> uuid.UUID | None:
        """Use one free reply. Returns its ledger id, or None if none is left."""
        settings = await load_scene_settings(self.session)
        now = self._clock()
        today = now.astimezone(self.tz).date()
        user = (
            await self.session.execute(
                select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
            )
        ).scalar_one()

        query = select(func.count()).select_from(CreditTransaction).where(CreditTransaction.user_id == user_id)
        if settings.is_free_period(today):
            reason, limit = f"scene_day:{scene}", settings.daily_free
            start = datetime.combine(today, time.min, tzinfo=self.tz)
            query = query.where(CreditTransaction.reason.like("scene_day:%"), CreditTransaction.created_at >= start)
        else:
            reason, limit = f"scene_try:{scene}", settings.paid_free
            query = query.where(CreditTransaction.reason == reason)

        if (await self.session.execute(query)).scalar_one() >= limit:
            await self.session.commit()  # releases the lock
            return None
        row = CreditTransaction(
            id=uuid.uuid4(), user_id=user_id, amount=0, balance_after=user.credits,
            reason=reason, conversation_id=conversation_id, created_at=now,
        )
        self.session.add(row)
        await self.session.commit()
        return row.id

    async def give_back(self, ledger_id) -> None:
        """The reply failed: the free slot was not used after all."""
        await self.session.execute(delete(CreditTransaction).where(CreditTransaction.id == ledger_id))
        await self.session.commit()
