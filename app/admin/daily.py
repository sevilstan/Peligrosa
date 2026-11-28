"""Per-day numbers for the admin panel. Counts only: no names, no message text.

Days are calendar days in the operator's time zone (ADMIN_TIMEZONE).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.models.credit_transaction import CreditTransaction
from app.models.image_generation import ImageGeneration
from app.models.message import Message
from app.models.star_payment import StarPayment
from app.models.user import User

MAX_DAYS = 90


@dataclass
class DayRow:
    day: date
    new_users: int = 0
    active_users: int = 0
    messages: int = 0
    credits_spent: int = 0
    stars_paid: int = 0
    pictures: int = 0  # pictures delivered into chats
    provider_calls: int = 0  # real image-provider calls
    provider_failed: int = 0
    xavira_credits: float = 0.0


@dataclass(frozen=True)
class Report:
    days: tuple[DayRow, ...]  # newest first
    last_activity: datetime | None  # latest user message


class DailyReport:
    def __init__(self, session, tz_name: str = "Europe/Istanbul", clock=lambda: datetime.now(timezone.utc)):
        self.session = session
        self.tz_name = tz_name
        self.tz = ZoneInfo(tz_name)  # raises for an unknown name
        self.clock = clock

    def _local_day(self, column):
        return func.date(func.timezone(self.tz_name, column))

    async def collect(self, days: int = 14) -> Report:
        days = max(1, min(int(days), MAX_DAYS))
        today = self.clock().astimezone(self.tz).date()
        first = today - timedelta(days=days - 1)
        start = datetime.combine(first, datetime.min.time(), tzinfo=self.tz)
        rows = {first + timedelta(days=i): DayRow(first + timedelta(days=i)) for i in range(days)}

        async def fill(column, query, field, cast=int):
            for day, value in (await self.session.execute(query)).all():
                if day in rows:
                    setattr(rows[day], field, cast(value or 0))

        user_msg = (Message.sender_user_id.is_not(None), Message.created_at >= start)
        d = self._local_day(Message.created_at)
        await fill(None, select(d, func.count()).where(*user_msg).group_by(d), "messages")
        await fill(
            None,
            select(d, func.count(func.distinct(Message.sender_user_id))).where(*user_msg).group_by(d),
            "active_users",
        )
        await fill(
            None,
            select(d, func.count()).where(Message.message_type == "image", Message.created_at >= start).group_by(d),
            "pictures",
        )

        d = self._local_day(User.created_at)
        await fill(None, select(d, func.count()).where(User.created_at >= start).group_by(d), "new_users")

        d = self._local_day(CreditTransaction.created_at)
        await fill(
            None,
            select(d, -func.sum(CreditTransaction.amount))
            .where(CreditTransaction.amount < 0, CreditTransaction.created_at >= start)
            .group_by(d),
            "credits_spent",
        )

        d = self._local_day(StarPayment.created_at)
        await fill(
            None,
            select(d, func.sum(StarPayment.stars))
            .where(StarPayment.status == "paid", StarPayment.created_at >= start)
            .group_by(d),
            "stars_paid",
        )

        d = self._local_day(ImageGeneration.created_at)
        called = (ImageGeneration.source == "provider", ImageGeneration.created_at >= start)
        await fill(None, select(d, func.count()).where(*called).group_by(d), "provider_calls")
        await fill(
            None,
            select(d, func.count()).where(*called, ImageGeneration.status != "ok").group_by(d),
            "provider_failed",
        )
        await fill(
            None,
            select(d, func.sum(ImageGeneration.provider_credits)).where(*called).group_by(d),
            "xavira_credits",
            cast=float,
        )

        last = (
            await self.session.execute(select(func.max(Message.created_at)).where(Message.sender_user_id.is_not(None)))
        ).scalar()
        return Report(days=tuple(sorted(rows.values(), key=lambda r: r.day, reverse=True)), last_activity=last)
