"""Тонкий транспорт Aiogram: Telegram API не содержит бизнес-правил."""
import asyncio
from contextlib import suppress
from io import BytesIO
from datetime import UTC, datetime
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command, CommandObject, Filter
from aiogram.types import (BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats, ChatMemberUpdated,
                           BufferedInputFile, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup,
                           Update)
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
import qrcode
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import ContentSettings, CustomerProfile, DiscountProgram, ReferralLink, TelegramGroup
from app.services import ReferralService
from app.outbox import deliver_pending_notifications
from app.telegram_gateway import verify_bot_can_invite, verify_group_owner
from app.ai_content import (ContentGenerationError, daily_content_loop, publication_hours,
                            publish_group_post, publish_owner_post)

router = Router()
PROFILE_BUTTON = "💳 Моя скидка и ссылка"
GROUP_MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=PROFILE_BUTTON)]],
    resize_keyboard=True,
    is_persistent=True,
    input_field_placeholder="Откройте свой профиль",
)
OWNER_REPLY_MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="⚙️ Настройки")]],
    resize_keyboard=True,
    is_persistent=True,
    input_field_placeholder="Откройте настройки",
)
OWNER_EDITING: dict[int, tuple[str, str]] = {}


class OwnerEditingFilter(Filter):
    """Пропускает ввод только для владельца, который уже выбрал параметр."""

    async def __call__(self, message: Message) -> bool:
        return message.from_user is not None and message.from_user.id in OWNER_EDITING


async def find_group(session, identifier: str) -> TelegramGroup | None:
    """Принимает UUID программы или удобный для пользователя Telegram ID чата."""
    group = await session.get(TelegramGroup, identifier)
    if group is not None:
        return group
    try:
        chat_id = int(identifier)
    except ValueError:
        return None
    return await session.scalar(select(TelegramGroup).where(TelegramGroup.telegram_chat_id == chat_id))


def format_bp(value: int) -> str:
    """Форматирует целые базисные пункты без арифметики float."""
    return f"{value // 100}.{value % 100:02d}%"


def parse_bp(value: str) -> int | None:
    """Парсит процент без float: «3», «3.5», «3,50» → базисные пункты."""
    normalized = value.strip().replace(",", ".")
    if normalized.count(".") > 1:
        return None
    whole, dot, fractional = normalized.partition(".")
    if not whole.isdigit() or (dot and (not fractional.isdigit() or len(fractional) > 2)):
        return None
    return int(whole) * 100 + int((fractional + "00")[:2])


def owner_settings_keyboard(group_id: str, initial_bp: int, bonus_bp: int, maximum_bp: int) -> InlineKeyboardMarkup:
    """Формирует компактное меню изменения трёх параметров программы."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Старт: {format_bp(initial_bp)}", callback_data=f"owner:set:{group_id}:initial")],
        [InlineKeyboardButton(text=f"Бонус: {format_bp(bonus_bp)}", callback_data=f"owner:set:{group_id}:bonus")],
        [InlineKeyboardButton(text=f"Максимум: {format_bp(maximum_bp)}", callback_data=f"owner:set:{group_id}:maximum")],
        [InlineKeyboardButton(text="🤖 AI-контент и публикации", callback_data=f"owner:content:{group_id}")],
        [InlineKeyboardButton(text="← К списку групп", callback_data="owner:groups")],
    ])


def content_settings_keyboard(group_id: str, content: ContentSettings) -> InlineKeyboardMarkup:
    """Формирует меню управления AI-контентом для одной группы."""
    state = "🟢 Автопубликация включена" if content.is_enabled else "⚪ Автопубликация выключена"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=state, callback_data=f"owner:content_toggle:{group_id}")],
        [InlineKeyboardButton(text=f"🕒 Первый пост: {content.first_publish_hour:02d}:00", callback_data=f"owner:content_set:{group_id}:hour")],
        [InlineKeyboardButton(text=f"📰 Постов в день: {content.posts_per_day}", callback_data=f"owner:content_set:{group_id}:count")],
        [InlineKeyboardButton(text=f"📏 Ориентир длины: {content.post_max_chars} знаков", callback_data=f"owner:content_set:{group_id}:length")],
        [InlineKeyboardButton(text="🔑 Ключевые слова", callback_data=f"owner:content_set:{group_id}:keywords")],
        [InlineKeyboardButton(text="✍️ Редактировать промпт", callback_data=f"owner:content_set:{group_id}:prompt")],
        [InlineKeyboardButton(text=f"🔗 Ресурс: {content.promoted_resource}", callback_data=f"owner:content_set:{group_id}:resource")],
        [InlineKeyboardButton(text="📝 Сгенерировать пост сейчас", callback_data=f"owner:content_generate:{group_id}")],
        [InlineKeyboardButton(text="📤 Опубликовать свой пост", callback_data=f"owner:content_own:{group_id}")],
        [InlineKeyboardButton(text="← К скидкам", callback_data=f"owner:show:{group_id}")],
    ])


async def owner_group_is_valid(bot: Bot, owner_tg_id: int, group_id: str):
    """Совмещает проверку изоляции БД и фактических прав в Telegram."""
    async with SessionLocal() as session:
        group = await ReferralService(session).owned_group(owner_tg_id, group_id)
    if group is None:
        return None
    return group if await verify_group_owner(bot, group.telegram_chat_id, owner_tg_id) else None


async def owner_settings_text(group_id: str) -> tuple[str, InlineKeyboardMarkup]:
    async with SessionLocal() as session:
        program = await session.scalar(select(DiscountProgram).where(DiscountProgram.group_id == group_id))
    if program is None:
        raise LookupError("Программа не найдена")
    text = (
        "⚙️ Настройки реферальной программы\n\n"
        f"Стартовая скидка: {format_bp(program.initial_discount_bp)}\n"
        f"Бонус за приглашение: {format_bp(program.bonus_per_referral_bp)}\n"
        f"Максимальная скидка: {format_bp(program.max_discount_bp)}\n\n"
        "Новые значения применяются только к будущим операциям."
    )
    return text, owner_settings_keyboard(group_id, program.initial_discount_bp,
                                        program.bonus_per_referral_bp, program.max_discount_bp)


async def owner_content_text(group_id: str) -> tuple[str, InlineKeyboardMarkup]:
    """Возвращает настройки генерации для показа только владельцу группы."""
    async with SessionLocal() as session:
        content = await ReferralService(session).content_settings(group_id)
    hours = ", ".join(f"{hour:02d}:00" for hour in publication_hours(
        content.first_publish_hour, content.posts_per_day))
    text = (
        "🤖 AI-редактор ViralClub\n\n"
        "Помощник создаёт и публикует полезные посты для вашей Telegram-группы: "
        "раскрывает выбранную тему, нативно рекламирует ваш ресурс и напоминает участникам "
        "о накопленной скидке.\n\n"
        f"Автопубликация: {'включена' if content.is_enabled else 'выключена'}\n"
        f"Публикации: {content.posts_per_day} в день ({hours})\n"
        f"Ориентир длины для AI: {content.post_max_chars} знаков\n"
        f"Ключевые слова: {content.keywords}\n"
        f"Рекламируемый ресурс: {content.promoted_resource}\n\n"
        "Промпт:\n" + content.prompt
    )
    return text, content_settings_keyboard(group_id, content)


def profile_card_image(discount_bp: int, invitations: int, max_discount_bp: int) -> bytes:
    """Рисует компактную карточку, одинаково читаемую в desktop и mobile Telegram."""
    width, height, padding = 1080, 540, 60
    image = Image.new("RGB", (width, height), "#F7F7FC")
    draw = ImageDraw.Draw(image)
    font_path = next((path for path in (
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ) if path.exists()), None)
    title_font = ImageFont.truetype(str(font_path), 46) if font_path else ImageFont.load_default(size=46)
    body_font = ImageFont.truetype(str(font_path), 32) if font_path else ImageFont.load_default(size=32)
    value_font = ImageFont.truetype(str(font_path), 36) if font_path else ImageFont.load_default(size=36)
    draw.rounded_rectangle((0, 0, width, 112), radius=0, fill="#6841F3")
    draw.text((padding, 30), "Ваш профиль скидки", fill="white", font=title_font)
    draw.text((padding, 154), "Ваша скидка", fill="#575968", font=body_font)
    draw.text((padding, 198), format_bp(discount_bp), fill="#252532", font=value_font)
    draw.text((420, 154), "Ваша цель", fill="#575968", font=body_font)
    draw.text((420, 198), format_bp(max_discount_bp), fill="#252532", font=value_font)
    draw.text((690, 154), "Приглашено", fill="#575968", font=body_font)
    draw.text((690, 198), str(invitations), fill="#252532", font=value_font)
    draw.text((padding, 292), "Прогресс скидки", fill="#30303D", font=body_font)
    bar_top, bar_bottom = 350, 410
    track = (padding, bar_top, width - padding, bar_bottom)
    draw.rounded_rectangle(track, radius=26, fill="#E7E8F0")
    ratio = 0 if max_discount_bp <= 0 else min(1.0, discount_bp / max_discount_bp)
    fill_right = padding + int((width - padding * 2) * ratio)
    if fill_right > padding:
        for x in range(padding, fill_right):
            step = (x - padding) / max(1, fill_right - padding)
            color = (119 + int(70 * step), 65 + int(35 * step), 255)
            draw.line((x, bar_top, x, bar_bottom), fill=color, width=1)
        draw.rounded_rectangle((padding, bar_top, fill_right, bar_bottom), radius=26,
                               outline="#7741FF", width=1)
    current = format_bp(discount_bp)
    maximum = format_bp(max_discount_bp)
    current_box = draw.textbbox((0, 0), current, font=body_font)
    marker_x = min(width - padding - (current_box[2] - current_box[0]), max(padding, fill_right - 20))
    draw.text((marker_x, 422), current, fill="#6841F3", font=body_font)
    maximum_box = draw.textbbox((0, 0), maximum, font=body_font)
    draw.text((padding, 466), "0%", fill="#737586", font=body_font)
    draw.text((width - padding - (maximum_box[2] - maximum_box[0]), 466), maximum,
              fill="#737586", font=body_font)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def send_private_cabinet(bot: Bot, recipient_id: int, telegram_chat_id: int) -> None:
    """Отправляет персональные данные только в личный чат пользователя с ботом."""
    async with SessionLocal() as session:
        group = await session.scalar(select(TelegramGroup).where(
            TelegramGroup.telegram_chat_id == telegram_chat_id, TelegramGroup.is_active.is_(True)))
        if group is None:
            raise LookupError("Для этой группы программа пока не подключена")
        service = ReferralService(session)
        data = await service.cabinet_data(group.id, recipient_id)
        link = await session.scalar(select(ReferralLink).where(
            ReferralLink.group_id == group.id, ReferralLink.referrer_profile_id == data.profile_id,
            ReferralLink.is_active.is_(True)))
        if link is None:
            created = await bot.create_chat_invite_link(chat_id=group.telegram_chat_id,
                name=f"vc-{data.profile_id[:8]}")
            link = await service.save_referral_link(group.id, data.profile_id, created.invite_link)
        referral_url = link.telegram_invite_link
    await bot.send_photo(
        chat_id=recipient_id,
        photo=BufferedInputFile(
            profile_card_image(data.discount_bp, data.invitations_count, data.max_discount_bp),
            "discount-profile.png",
        ),
    )
    image = qrcode.make(referral_url)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    await bot.send_photo(
        chat_id=recipient_id,
        photo=BufferedInputFile(buffer.getvalue(), "referral-qr.png"),
        caption="🔗 Ваша реферальная ссылка:\n" + referral_url,
    )


def became_member(event: ChatMemberUpdated) -> bool:
    """Определяет переход из non-member в member/admin/restricted участника."""
    return event.old_chat_member.status in {"left", "kicked"} and event.new_chat_member.status in {
        "member", "administrator", "restricted", "creator",
    }


def became_left(event: ChatMemberUpdated) -> bool:
    return event.old_chat_member.status in {"member", "administrator", "restricted", "creator"} and \
        event.new_chat_member.status in {"left", "kicked"}


@router.message(Command("start"), F.chat.type.in_({"group", "supergroup"}))
@router.message(Command("consent"), F.chat.type.in_({"group", "supergroup"}))
async def private_only_command_in_group(message: Message) -> None:
    """Убирает личные команды из группы: согласие нельзя запрашивать публично."""
    try:
        await message.delete()
    except TelegramAPIError:
        pass


@router.message(Command("start"), F.chat.type == "private")
async def start(message: Message, command: CommandObject, bot: Bot) -> None:
    if command.args and command.args.startswith("profile_"):
        try:
            await send_private_cabinet(bot, message.from_user.id, int(command.args.removeprefix("profile_")))  # type: ignore[union-attr]
        except (LookupError, ValueError):
            await message.answer("Не удалось открыть профиль. Вернитесь в группу и нажмите кнопку ещё раз.")
        return
    await message.answer(
        "Для участия подтвердите согласие: /consent. Политика: " + settings.privacy_policy_url,
        reply_markup=OWNER_REPLY_MENU,
    )


@router.message(Command("chat_id"), F.chat.type.in_({"group", "supergroup"}))
async def chat_id(message: Message) -> None:
    """Показывает ID группы владельцу для безопасного подключения программы."""
    await message.answer(f"ID этой группы: `{message.chat.id}`", parse_mode="Markdown")


@router.message(Command("claim_group"), F.chat.type == "private")
async def claim_group(message: Message, command: CommandObject, bot: Bot) -> None:
    """Приватно перепривязывает группу только оператору платформы и её создателю."""
    if message.from_user is None or message.from_user.id != settings.platform_admin_telegram_id:
        await message.answer("Эта команда доступна только оператору платформы.")
        return
    try:
        chat_id = int(command.args or "")
    except ValueError:
        await message.answer("Укажите ID группы: /claim_group -1001234567890")
        return
    progress = await message.answer("⏳ Проверяю права и подключаю группу…")
    try:
        is_owner = await asyncio.wait_for(
            verify_group_owner(bot, chat_id, message.from_user.id), timeout=12)
        if not is_owner:
            await progress.edit_text("Вы должны быть создателем этой Telegram-группы.")
            return
        can_invite = await asyncio.wait_for(verify_bot_can_invite(chat_id), timeout=12)
        if not can_invite:
            await progress.edit_text(
                "У бота нет прав администратора или права приглашать пользователей в этой группе.")
            return
        chat = await asyncio.wait_for(bot.get_chat(chat_id), timeout=12)
        async with SessionLocal() as session:
            group = await ReferralService(session).connect_group_by_telegram_owner(
                message.from_user.id, chat_id, chat.title or "", allow_reassign=True)
    except (TelegramAPIError, TimeoutError):
        await progress.edit_text("Не удалось прочитать группу за 12 секунд. Проверьте её ID и права бота.")
        return
    await progress.edit_text(f"✅ Группа «{group.title}» подключена к вашему бизнесу.")


@router.message(Command("cleanup"), F.chat.type == "private")
async def cleanup_empty_businesses(message: Message) -> None:
    """Удаляет только пустые записи бизнеса текущего пользователя."""
    if message.from_user is None:
        return
    async with SessionLocal() as session:
        deleted_count = await ReferralService(session).delete_empty_businesses(message.from_user.id)
    await message.answer(f"Удалено пустых записей бизнеса: {deleted_count}.")


@router.message(Command("my_id"), F.chat.type == "private")
async def my_id(message: Message) -> None:
    """Показывает пользователю его Telegram ID для первичного подключения бизнеса."""
    await message.answer(f"Ваш Telegram ID: `{message.from_user.id}`", parse_mode="Markdown")


@router.message(Command("profile"), F.chat.type.in_({"group", "supergroup"}))
@router.message(F.text == PROFILE_BUTTON, F.chat.type.in_({"group", "supergroup"}))
async def profile(message: Message, bot: Bot) -> None:
    """Присылает личный кабинет в private chat, не раскрывая данные в группе."""
    try:
        await send_private_cabinet(bot, message.from_user.id, message.chat.id)  # type: ignore[union-attr]
    except TelegramForbiddenError:
        # Telegram не даёт написать пользователю, пока он ни разу не открыл личный чат с ботом.
        # Не сообщаем об этом публично: личные шаги участника не должны быть видны группе.
        try:
            await message.delete()
        except TelegramAPIError:
            pass
        return
    except LookupError:
        # Не показываем служебную ошибку всем участникам группы.
        try:
            await message.delete()
        except TelegramAPIError:
            pass
        return
    try:
        await message.delete()
    except TelegramAPIError:
        # Удаление зависит от прав бота в конкретной группе и не влияет на выдачу профиля.
        pass


@router.message(Command("menu"), F.chat.type.in_({"group", "supergroup"}))
async def menu(message: Message) -> None:
    """Включает единственную Reply-кнопку профиля для участников этой группы."""
    # Reply-клавиатура Telegram живёт вместе с сообщением бота. Сообщение оставляем,
    # иначе мобильный клиент скрывает кнопку сразу после его удаления.
    await message.answer("💳 Меню профиля активно.", reply_markup=GROUP_MENU)
    try:
        await message.delete()
    except TelegramAPIError:
        pass


@router.message(Command("consent"), F.chat.type == "private")
async def consent(message: Message) -> None:
    async with SessionLocal() as session:
        await ReferralService(session).accept_consent(message.from_user.id, "v1")  # type: ignore[union-attr]
    await message.answer("Согласие сохранено. Используйте /cabinet <id_группы>.")


@router.message(Command("api_key"))
async def api_key(message: Message) -> None:
    """Выдаёт владельцу новый ключ доступа к HTTP API в личном чате."""
    async with SessionLocal() as session:
        try:
            token = await ReferralService(session).issue_api_token(message.from_user.id)  # type: ignore[union-attr]
        except LookupError:
            await message.answer("Сначала зарегистрируйте бизнес.")
            return
    await message.answer("Ключ API (показывается один раз):\n`" + token + "`", parse_mode="Markdown")


@router.message(Command("owner"), F.chat.type == "private")
async def owner_menu(message: Message) -> None:
    """Оставлен как совместимый способ показать Reply-кнопку настроек."""
    await message.answer("⚙️ Настройки доступны в кнопке ниже.", reply_markup=OWNER_REPLY_MENU)


@router.message(F.text == "⚙️ Настройки", F.chat.type == "private")
async def owner_reply_settings(message: Message) -> None:
    """Открывает список доступных владельцу групп после Reply-кнопки."""
    async with SessionLocal() as session:
        groups = await ReferralService(session).owned_groups(message.from_user.id)  # type: ignore[union-attr]
    if not groups:
        await message.answer(
            "Хотите подключить такого бота для управления реферальными ссылками "
            "в своей группе?\n\nОбратитесь ко мне: @vit_000007"
        )
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=group.title or str(group.telegram_chat_id),
                             callback_data=f"owner:show:{group.id}"),
    ] for group in groups])
    await message.answer("⚙️ Выберите группу для настройки скидок:", reply_markup=keyboard)


@router.message(Command("settings"), F.chat.type == "private")
async def owner_settings_command(message: Message) -> None:
    """Открывает те же настройки из стандартного меню команд Telegram."""
    await owner_reply_settings(message)


@router.callback_query(F.data == "owner:settings")
async def owner_settings_entry(callback: CallbackQuery) -> None:
    async with SessionLocal() as session:
        groups = await ReferralService(session).owned_groups(callback.from_user.id)
    if not groups or callback.message is None:
        await callback.answer("У вас нет подключённых групп", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=group.title or str(group.telegram_chat_id),
                             callback_data=f"owner:show:{group.id}"),
    ] for group in groups])
    await callback.message.edit_text("⚙️ Выберите группу для настройки скидок:", reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data == "owner:groups")
async def owner_groups_callback(callback: CallbackQuery) -> None:
    async with SessionLocal() as session:
        groups = await ReferralService(session).owned_groups(callback.from_user.id)
    if not groups or callback.message is None:
        await callback.answer("Группы не найдены", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=group.title or str(group.telegram_chat_id),
                             callback_data=f"owner:show:{group.id}"),
    ] for group in groups])
    await callback.message.edit_text("⚙️ Выберите группу для настройки скидок:", reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.startswith("owner:show:"))
async def owner_show_group(callback: CallbackQuery, bot: Bot) -> None:
    if callback.message is None or callback.data is None:
        return
    group_id = callback.data.removeprefix("owner:show:")
    group = await owner_group_is_valid(bot, callback.from_user.id, group_id)
    if group is None:
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    text, keyboard = await owner_settings_text(group.id)
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.startswith("owner:content:"))
async def owner_content(callback: CallbackQuery, bot: Bot) -> None:
    if callback.message is None or callback.data is None:
        return
    group = await owner_group_is_valid(bot, callback.from_user.id, callback.data.removeprefix("owner:content:"))
    if group is None:
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    text, keyboard = await owner_content_text(group.id)
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.startswith("owner:content_toggle:"))
async def owner_content_toggle(callback: CallbackQuery, bot: Bot) -> None:
    if callback.message is None or callback.data is None:
        return
    group = await owner_group_is_valid(bot, callback.from_user.id, callback.data.removeprefix("owner:content_toggle:"))
    if group is None:
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    async with SessionLocal() as session:
        content = await ReferralService(session).content_settings(group.id)
        content.is_enabled = not content.is_enabled
        await session.commit()
    text, keyboard = await owner_content_text(group.id)
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.startswith("owner:content_set:"))
async def owner_content_set(callback: CallbackQuery, bot: Bot) -> None:
    if callback.message is None or callback.data is None:
        return
    _, _, group_id, field = callback.data.split(":", maxsplit=3)
    group = await owner_group_is_valid(bot, callback.from_user.id, group_id)
    if group is None or field not in {"hour", "count", "length", "keywords", "prompt", "resource"}:
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    OWNER_EDITING[callback.from_user.id] = (group.id, f"content_{field}")
    instructions = {
        "hour": "Введите час первой публикации от 0 до 23, например 10.",
        "count": "Введите количество постов в день от 1 до 6.",
        "length": "Введите ориентир длины AI-поста от 300 до 4000 знаков. Текст от модели не обрезается.",
        "keywords": "Отправьте ключевые слова или темы через запятую (до 500 знаков).",
        "prompt": "Отправьте новый промпт одним сообщением (до 4000 знаков).",
        "resource": "Отправьте рекламируемый ресурс, например @MBTI_testing_bot.",
    }
    await callback.message.answer(instructions[field] + "\nДля отмены отправьте: отмена")
    await callback.answer()


@router.callback_query(F.data.startswith("owner:content_generate:"))
async def owner_content_generate(callback: CallbackQuery, bot: Bot) -> None:
    if callback.message is None or callback.data is None:
        return
    group = await owner_group_is_valid(bot, callback.from_user.id, callback.data.removeprefix("owner:content_generate:"))
    if group is None:
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    async with SessionLocal() as session:
        content = await ReferralService(session).content_settings(group.id)
    await callback.answer("✍️ Пишу пост — подождите.")
    status_message = await callback.message.answer("✍️ Пишу пост… Пожалуйста, дождитесь публикации.")
    typing_task = asyncio.create_task(keep_typing(bot, callback.from_user.id))
    try:
        generated = await publish_group_post(bot, group, content)
    except ContentGenerationError as error:
        await status_message.edit_text(f"⚠️ Не удалось опубликовать пост: {error}")
        return
    finally:
        typing_task.cancel()
        with suppress(asyncio.CancelledError):
            await typing_task
    await status_message.edit_text("✅ Пост опубликован.\nМодель: `" + generated.model + "`", parse_mode="Markdown")


@router.callback_query(F.data.startswith("owner:content_own:"))
async def owner_content_own(callback: CallbackQuery, bot: Bot) -> None:
    """Переводит владельца в режим отправки его собственного поста в выбранную группу."""
    if callback.message is None or callback.data is None:
        return
    group = await owner_group_is_valid(bot, callback.from_user.id, callback.data.removeprefix("owner:content_own:"))
    if group is None:
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    OWNER_EDITING[callback.from_user.id] = (group.id, "content_own_post")
    await callback.message.answer(
        "Отправьте текст своего поста одним сообщением. Он будет опубликован в группе без генерации. "
        "Допустимо до 4096 символов.\nДля отмены отправьте: отмена"
    )
    await callback.answer()


async def keep_typing(bot: Bot, chat_id: int) -> None:
    """Показывает штатную анимацию Telegram «печатает» до конца генерации."""
    while True:
        await bot.send_chat_action(chat_id, ChatAction.TYPING)
        await asyncio.sleep(4)


@router.callback_query(F.data.startswith("owner:set:"))
async def owner_set_value(callback: CallbackQuery, bot: Bot) -> None:
    if callback.message is None or callback.data is None:
        return
    _, _, group_id, field = callback.data.split(":", maxsplit=3)
    if field not in {"initial", "bonus", "maximum"} or not await owner_group_is_valid(
        bot, callback.from_user.id, group_id):
        await callback.answer("Нет прав владельца этой группы", show_alert=True)
        return
    OWNER_EDITING[callback.from_user.id] = (group_id, field)
    labels = {
        "initial": "стартовую скидку",
        "bonus": "прибавку за приглашение",
        "maximum": "максимальную скидку",
    }
    await callback.message.answer(
        f"Введите {labels[field]} в процентах, например `3.00` или `0.01`.\n"
        "Для отмены отправьте: отмена",
        parse_mode="Markdown",
    )
    await callback.answer()


@router.message(OwnerEditingFilter(), F.chat.type == "private")
async def owner_value_input(message: Message, bot: Bot) -> None:
    """Принимает ровно одно число после выбора параметра владельцем."""
    if message.from_user is None or message.from_user.id not in OWNER_EDITING or not message.text:
        return
    group_id, field = OWNER_EDITING[message.from_user.id]
    if message.text.strip().lower() == "отмена":
        OWNER_EDITING.pop(message.from_user.id, None)
        await message.answer("Изменение отменено.")
        return
    if field.startswith("content_"):
        group = await owner_group_is_valid(bot, message.from_user.id, group_id)
        if group is None:
            OWNER_EDITING.pop(message.from_user.id, None)
            await message.answer("Нет прав владельца этой группы.")
            return
        raw_value = message.text.strip()
        if field == "content_own_post":
            if not 1 <= len(raw_value) <= 4096:
                await message.answer("Текст поста должен быть длиной от 1 до 4096 символов.")
                return
            try:
                await publish_owner_post(bot, group, raw_value)
            except TelegramAPIError:
                await message.answer("Не удалось опубликовать пост в группе. Проверьте права бота.")
                return
            OWNER_EDITING.pop(message.from_user.id, None)
            await message.answer("✅ Ваш пост опубликован.")
            return
        async with SessionLocal() as session:
            content = await ReferralService(session).content_settings(group.id)
            try:
                if field == "content_hour":
                    value = int(raw_value)
                    if not 0 <= value <= 23:
                        raise ValueError
                    content.first_publish_hour = value
                elif field == "content_count":
                    value = int(raw_value)
                    if not 1 <= value <= 6:
                        raise ValueError
                    content.posts_per_day = value
                elif field == "content_length":
                    value = int(raw_value)
                    if not 300 <= value <= 4000:
                        raise ValueError
                    content.post_max_chars = value
                elif field == "content_keywords":
                    if not 1 <= len(raw_value) <= 500:
                        raise ValueError
                    content.keywords = raw_value
                elif field == "content_prompt":
                    if not 100 <= len(raw_value) <= 4000:
                        raise ValueError
                    content.prompt = raw_value
                elif field == "content_resource":
                    if not 1 <= len(raw_value) <= 128:
                        raise ValueError
                    content.promoted_resource = raw_value
                else:
                    raise ValueError
            except ValueError:
                hints = {
                    "content_hour": "Введите целый час от 0 до 23.",
                    "content_count": "Введите число постов от 1 до 6.",
                    "content_length": "Введите ориентир длины от 300 до 4000 знаков.",
                    "content_keywords": "Ключевые слова должны быть длиной от 1 до 500 знаков.",
                    "content_prompt": "Промпт должен быть длиной от 100 до 4000 знаков.",
                    "content_resource": "Ресурс должен быть не длиннее 128 символов.",
                }
                await message.answer(hints[field])
                return
            await session.commit()
        OWNER_EDITING.pop(message.from_user.id, None)
        text, keyboard = await owner_content_text(group.id)
        await message.answer("✅ Настройки AI-контента сохранены.")
        await message.answer(text, reply_markup=keyboard)
        return
    value = parse_bp(message.text)
    if value is None:
        await message.answer("Введите неотрицательное число с точностью до сотых, например 3.00.")
        return
    group = await owner_group_is_valid(bot, message.from_user.id, group_id)
    if group is None:
        OWNER_EDITING.pop(message.from_user.id, None)
        await message.answer("Нет прав владельца этой группы.")
        return
    async with SessionLocal() as session:
        service = ReferralService(session)
        program = await session.scalar(select(DiscountProgram).where(DiscountProgram.group_id == group.id))
        if program is None:
            OWNER_EDITING.pop(message.from_user.id, None)
            await message.answer("Программа не найдена.")
            return
        initial = value if field == "initial" else program.initial_discount_bp
        bonus = value if field == "bonus" else program.bonus_per_referral_bp
        maximum = value if field == "maximum" else program.max_discount_bp
        try:
            await service.configure_program(group.id, initial, bonus, maximum)
        except ValueError:
            await message.answer("Нельзя сохранить: стартовая скидка не может быть больше максимальной.")
            return
    OWNER_EDITING.pop(message.from_user.id, None)
    text, keyboard = await owner_settings_text(group.id)
    await message.answer("✅ Настройки сохранены.")
    await message.answer(text, reply_markup=keyboard)


@router.message(Command("delete_data"))
async def delete_data(message: Message) -> None:
    """Отключает собственные профили от будущих операций."""
    async with SessionLocal() as session:
        count = await ReferralService(session).delete_customer_data(message.from_user.id)  # type: ignore[union-attr]
    await message.answer(f"Профили отключены: {count}. Аудит хранится по политике хранения данных.")


@router.message(Command("cabinet"))
async def cabinet(message: Message, command: CommandObject) -> None:
    if not command.args:
        await message.answer("Укажите идентификатор программы: /cabinet <id_группы>")
        return
    async with SessionLocal() as session:
        service = ReferralService(session)
        group = await find_group(session, command.args)
        if group is None or not group.is_active:
            await message.answer("Активная группа не найдена.")
            return
        profile = await service.create_profile(group.id, message.from_user.id)  # type: ignore[union-attr]
    await message.answer(f"Ваша скидка: {profile.discount_bp / 100:.2f}%")


@router.message(Command("link"))
async def issue_link(message: Message, command: CommandObject, bot: Bot) -> None:
    """Создаёт бессрочную ссылку Telegram именно для профиля текущего клиента."""
    if not command.args:
        await message.answer("Укажите идентификатор программы: /link <id_группы>")
        return
    async with SessionLocal() as session:
        service = ReferralService(session)
        group = await find_group(session, command.args)
        if group is None or not group.is_active:
            await message.answer("Активная группа не найдена. Сначала подключите её через API с этим Telegram ID.")
            return
        profile = await service.create_profile(group.id, message.from_user.id)  # type: ignore[union-attr]
        existing = await session.scalar(select(ReferralLink).where(
            ReferralLink.group_id == group.id,
            ReferralLink.referrer_profile_id == profile.id,
        ))
        if existing is not None:
            await message.answer("Ваша реферальная ссылка: " + existing.telegram_invite_link)
            return
        # Telegram требует, чтобы invite link создавал именно бот-администратор.
        link = await bot.create_chat_invite_link(chat_id=group.telegram_chat_id,
                                                 name=f"vc-{profile.id[:8]}")
        saved = await service.save_referral_link(group.id, profile.id, link.invite_link)
    await message.answer("Ваша реферальная ссылка: " + saved.telegram_invite_link)


@router.chat_member(F.chat.type.in_({"group", "supergroup"}))
async def membership(event: ChatMemberUpdated, event_update: Update, bot: Bot) -> None:
    if became_left(event):
        async with SessionLocal() as session:
            await ReferralService(session).record_leave(update_id=event_update.update_id, chat_id=event.chat.id,
                telegram_user_id=event.new_chat_member.user.id,
                occurred_at=datetime.fromtimestamp(event.date.timestamp(), UTC))
        return
    if not became_member(event):
        return
    invite_link = event.invite_link.invite_link if event.invite_link else None
    async with SessionLocal() as session:
        result = await ReferralService(session).confirm_join(
            update_id=event_update.update_id,
            chat_id=event.chat.id, invitee_tg_id=event.new_chat_member.user.id,
            invite_link=invite_link, occurred_at=datetime.fromtimestamp(event.date.timestamp(), UTC),
        )
        await deliver_pending_notifications(bot)
        if result.status not in {"group_inactive", "duplicate_update", "not_first_join"}:
            group = await session.scalar(select(TelegramGroup).where(TelegramGroup.telegram_chat_id == event.chat.id))
            if group is not None:
                profile = await session.scalar(select(CustomerProfile).where(
                    CustomerProfile.group_id == group.id,
                    CustomerProfile.telegram_user_id == event.new_chat_member.user.id,
                ))
                if profile is not None:
                    exists = await session.scalar(select(ReferralLink).where(
                        ReferralLink.referrer_profile_id == profile.id))
                    if exists is None:
                        created = await bot.create_chat_invite_link(chat_id=group.telegram_chat_id,
                            name=f"vc-{profile.id[:8]}")
                        await ReferralService(session).save_referral_link(group.id, profile.id, created.invite_link)
    # Уведомления читаются отдельным worker; здесь не отправляем сообщения до коммита.


def create_dispatcher() -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    return dispatcher


async def run_polling() -> None:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN не задан")
    bot = Bot(settings.bot_token)
    await bot.set_my_commands([
        BotCommand(command="profile", description="Моя скидка и ссылка"),
    ], scope=BotCommandScopeAllGroupChats())
    await bot.set_my_commands([
        BotCommand(command="settings", description="Настройки группы"),
    ], scope=BotCommandScopeAllPrivateChats())
    content_task = asyncio.create_task(daily_content_loop(bot))
    try:
        await create_dispatcher().start_polling(bot, allowed_updates=["message", "chat_member", "callback_query"])
    finally:
        content_task.cancel()
