from datetime import UTC, datetime

from aiogram import Bot
from sqlalchemy import select

from app.db import SessionLocal
from app.models import OutboxMessage


async def deliver_pending_notifications(bot: Bot, limit: int = 100) -> int:
    """Повторяемо доставляет уведомления, созданные в уже подтверждённой транзакции."""
    delivered = 0
    async with SessionLocal() as session:
        messages = (await session.scalars(select(OutboxMessage).where(
            OutboxMessage.sent_at.is_(None)).order_by(OutboxMessage.created_at).limit(limit))).all()
        for message in messages:
            message.attempts += 1
            try:
                await bot.send_message(message.telegram_user_id, message.text)
            except Exception:
                continue
            message.sent_at = datetime.now(UTC)
            delivered += 1
        await session.commit()
    return delivered
