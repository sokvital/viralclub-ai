from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from app.config import settings


async def verify_bot_can_invite(chat_id: int) -> bool:
    """Проверяет права бота до сохранения группы в программе."""
    if not settings.bot_token:
        return False
    bot = Bot(settings.bot_token)
    try:
        bot_user = await bot.get_me()
        member = await bot.get_chat_member(chat_id, bot_user.id)
        return member.status in {"administrator", "creator"} and bool(
            getattr(member, "can_invite_users", member.status == "creator"))
    except TelegramAPIError:
        return False
    finally:
        await bot.session.close()


async def verify_group_owner(bot: Bot, chat_id: int, telegram_user_id: int) -> bool:
    """Проверяет, что пользователь остаётся создателем Telegram-группы."""
    try:
        member = await bot.get_chat_member(chat_id, telegram_user_id)
        return member.status in {"creator", "owner"}
    except TelegramAPIError:
        return False
