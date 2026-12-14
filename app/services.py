from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import secrets

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Business, CustomerProfile, DiscountProgram, Entrepreneur, FirstMembership,
    MembershipEvent, OutboxMessage, ReferralLink, ReferralReward, TelegramGroup,
    ContentSettings,
)


@dataclass(frozen=True)
class JoinResult:
    status: str
    referrer_telegram_user_id: int | None = None
    applied_bonus_bp: int = 0


@dataclass(frozen=True)
class CabinetData:
    profile_id: str
    discount_bp: int
    initial_discount_bp: int
    max_discount_bp: int
    invitations_count: int


class ReferralService:
    """Прикладные сценарии реферальной программы без зависимости от Telegram SDK."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_business(self, owner_tg_id: int, name: str) -> Business:
        owner = await self.session.scalar(select(Entrepreneur).where(Entrepreneur.telegram_user_id == owner_tg_id))
        if owner is None:
            owner = Entrepreneur(telegram_user_id=owner_tg_id)
            self.session.add(owner)
            await self.session.flush()
        business = Business(owner_id=owner.id, name=name)
        self.session.add(business)
        await self.session.commit()
        return business

    async def issue_api_token(self, owner_tg_id: int) -> str:
        """Выдаёт новый токен предпринимателя после его Telegram-аутентификации."""
        owner = await self.session.scalar(select(Entrepreneur).where(
            Entrepreneur.telegram_user_id == owner_tg_id))
        if owner is None:
            raise LookupError("Предприниматель не зарегистрирован")
        token = secrets.token_urlsafe(32)
        owner.api_token_hash = sha256(token.encode()).hexdigest()
        await self.session.commit()
        return token

    async def business_owned_by_token(self, business_id: str, token: str) -> bool:
        business = await self.session.get(Business, business_id)
        if business is None:
            return False
        owner = await self.session.get(Entrepreneur, business.owner_id)
        return owner is not None and owner.api_token_hash == sha256(token.encode()).hexdigest()

    async def group_owned_by_token(self, group_id: str, token: str) -> bool:
        group = await self.session.get(TelegramGroup, group_id)
        return group is not None and await self.business_owned_by_token(group.business_id, token)

    async def connect_group(self, business_id: str, chat_id: int, title: str) -> TelegramGroup:
        group = TelegramGroup(business_id=business_id, telegram_chat_id=chat_id, title=title)
        self.session.add(group)
        await self.session.flush()
        self.session.add(DiscountProgram(group_id=group.id))
        await self.session.commit()
        return group

    async def connect_group_by_telegram_owner(self, owner_tg_id: int, chat_id: int,
                                               title: str, *, allow_reassign: bool = False) -> TelegramGroup:
        """Подключает группу владельцу, подтверждённому Telegram на уровне bot handler.

        Уже подключённую группу нельзя передать другому владельцу без явного
        разрешения оператора платформы. История и программа при передаче не теряются.
        """
        group = await self.session.scalar(select(TelegramGroup).where(
            TelegramGroup.telegram_chat_id == chat_id))
        if group is not None:
            current_business = await self.session.get(Business, group.business_id)
            current_owner = (await self.session.get(Entrepreneur, current_business.owner_id)
                             if current_business is not None else None)
            if (current_owner is None or current_owner.telegram_user_id != owner_tg_id) and not allow_reassign:
                raise PermissionError("Группа уже подключена к другому владельцу")

        owner = await self.session.scalar(select(Entrepreneur).where(
            Entrepreneur.telegram_user_id == owner_tg_id))
        if owner is None:
            owner = Entrepreneur(telegram_user_id=owner_tg_id)
            self.session.add(owner)
            await self.session.flush()

        business = await self.session.scalar(select(Business).where(Business.owner_id == owner.id))
        if business is None:
            business = Business(owner_id=owner.id, name=title or "Telegram-группа")
            self.session.add(business)
            await self.session.flush()

        if group is None:
            group = TelegramGroup(business_id=business.id, telegram_chat_id=chat_id, title=title)
            self.session.add(group)
            await self.session.flush()
            self.session.add(DiscountProgram(group_id=group.id))
        else:
            group.business_id = business.id
            group.title = title
            group.is_active = True
            program = await self.session.scalar(select(DiscountProgram).where(
                DiscountProgram.group_id == group.id))
            if program is None:
                self.session.add(DiscountProgram(group_id=group.id))

        await self.session.commit()
        return group

    async def delete_empty_businesses(self, owner_tg_id: int) -> int:
        """Удаляет только пустые бизнесы владельца, не затрагивая группы и историю."""
        businesses = (await self.session.scalars(
            select(Business)
            .join(Entrepreneur, Business.owner_id == Entrepreneur.id)
            .where(Entrepreneur.telegram_user_id == owner_tg_id)
        )).all()
        empty_ids: list[str] = []
        for business in businesses:
            has_group = await self.session.scalar(select(TelegramGroup.id).where(
                TelegramGroup.business_id == business.id).limit(1))
            if has_group is None:
                empty_ids.append(business.id)
        if empty_ids:
            await self.session.execute(delete(Business).where(Business.id.in_(empty_ids)))
            await self.session.commit()
        return len(empty_ids)

    async def configure_program(self, group_id: str, initial_bp: int, bonus_bp: int, maximum_bp: int) -> DiscountProgram:
        if min(initial_bp, bonus_bp, maximum_bp) < 0 or initial_bp > maximum_bp:
            raise ValueError("Некорректные параметры скидки")
        program = await self.session.scalar(select(DiscountProgram).where(DiscountProgram.group_id == group_id))
        if program is None:
            raise LookupError("Программа не найдена")
        program.initial_discount_bp = initial_bp
        program.bonus_per_referral_bp = bonus_bp
        program.max_discount_bp = maximum_bp
        await self.session.commit()
        return program

    async def owned_groups(self, owner_tg_id: int) -> list[TelegramGroup]:
        """Возвращает только группы, принадлежащие указанному предпринимателю."""
        result = await self.session.scalars(
            select(TelegramGroup)
            .join(Business, TelegramGroup.business_id == Business.id)
            .join(Entrepreneur, Business.owner_id == Entrepreneur.id)
            .where(Entrepreneur.telegram_user_id == owner_tg_id, TelegramGroup.is_active.is_(True))
            .order_by(TelegramGroup.connected_at)
        )
        return list(result)

    async def owned_group(self, owner_tg_id: int, group_id: str) -> TelegramGroup | None:
        """Проверяет принадлежность группы владельцу на уровне БД."""
        return await self.session.scalar(
            select(TelegramGroup)
            .join(Business, TelegramGroup.business_id == Business.id)
            .join(Entrepreneur, Business.owner_id == Entrepreneur.id)
            .where(
                Entrepreneur.telegram_user_id == owner_tg_id,
                TelegramGroup.id == group_id,
                TelegramGroup.is_active.is_(True),
            )
        )

    async def content_settings(self, group_id: str) -> ContentSettings:
        """Возвращает настройки AI-контента, создавая безопасные значения по умолчанию."""
        content_settings = await self.session.scalar(select(ContentSettings).where(
            ContentSettings.group_id == group_id))
        if content_settings is not None:
            return content_settings
        content_settings = ContentSettings(group_id=group_id)
        self.session.add(content_settings)
        await self.session.commit()
        return content_settings

    async def create_profile(self, group_id: str, telegram_user_id: int) -> CustomerProfile:
        profile = await self.session.scalar(select(CustomerProfile).where(
            CustomerProfile.group_id == group_id, CustomerProfile.telegram_user_id == telegram_user_id,
        ))
        if profile is not None:
            return profile
        program = await self.session.scalar(select(DiscountProgram).where(DiscountProgram.group_id == group_id))
        if program is None:
            raise LookupError("Программа не найдена")
        profile = CustomerProfile(group_id=group_id, telegram_user_id=telegram_user_id,
                                  discount_bp=program.initial_discount_bp)
        self.session.add(profile)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            return await self.session.scalar(select(CustomerProfile).where(
                CustomerProfile.group_id == group_id, CustomerProfile.telegram_user_id == telegram_user_id,
            ))  # type: ignore[return-value]
        return profile

    async def save_referral_link(self, group_id: str, profile_id: str, invite_link: str) -> ReferralLink:
        current = await self.session.scalar(select(ReferralLink).where(
            ReferralLink.group_id == group_id, ReferralLink.referrer_profile_id == profile_id,
        ))
        if current is not None:
            return current
        link = ReferralLink(group_id=group_id, referrer_profile_id=profile_id,
                            telegram_invite_link=invite_link)
        self.session.add(link)
        await self.session.commit()
        return link

    async def cabinet_data(self, group_id: str, telegram_user_id: int) -> CabinetData:
        """Возвращает данные личного кабинета пользователя в одной программе."""
        profile = await self.create_profile(group_id, telegram_user_id)
        program = await self.session.scalar(select(DiscountProgram).where(DiscountProgram.group_id == group_id))
        if program is None:
            raise LookupError("Программа не найдена")
        invitations = await self.session.scalar(select(func.count(ReferralReward.id)).where(
            ReferralReward.group_id == group_id, ReferralReward.referrer_profile_id == profile.id))
        return CabinetData(profile.id, profile.discount_bp, program.initial_discount_bp,
                           program.max_discount_bp, invitations or 0)

    async def confirm_join(self, *, update_id: int, chat_id: int, invitee_tg_id: int,
                           invite_link: str | None, occurred_at: datetime) -> JoinResult:
        """Фиксирует вступление и начисляет бонус ровно один раз в одной транзакции."""
        async with self.session.begin():
            group = await self.session.scalar(select(TelegramGroup).where(
                TelegramGroup.telegram_chat_id == chat_id,
            ))
            if group is None or not group.is_active:
                return JoinResult("group_inactive")
            event = MembershipEvent(group_id=group.id, telegram_update_id=update_id,
                                    telegram_user_id=invitee_tg_id, event_type="joined", occurred_at=occurred_at)
            self.session.add(event)
            try:
                await self.session.flush()
            except IntegrityError:
                return JoinResult("duplicate_update")
            first = FirstMembership(group_id=group.id, telegram_user_id=invitee_tg_id, joined_event_id=event.id,
                                    joined_at=occurred_at)
            self.session.add(first)
            try:
                await self.session.flush()
            except IntegrityError:
                return JoinResult("not_first_join")
            # Новый наблюдаемый участник получает стартовую скидку своей программы.
            invitee_profile = await self.session.scalar(select(CustomerProfile).where(
                CustomerProfile.group_id == group.id, CustomerProfile.telegram_user_id == invitee_tg_id,
            ))
            if invitee_profile is None:
                program_for_invitee = await self.session.scalar(select(DiscountProgram).where(
                    DiscountProgram.group_id == group.id))
                if program_for_invitee is not None:
                    self.session.add(CustomerProfile(group_id=group.id, telegram_user_id=invitee_tg_id,
                        discount_bp=program_for_invitee.initial_discount_bp))
            if not invite_link:
                return JoinResult("no_referral")
            link = await self.session.scalar(select(ReferralLink).where(
                ReferralLink.group_id == group.id, ReferralLink.telegram_invite_link == invite_link,
                ReferralLink.is_active.is_(True),
            ))
            if link is None:
                return JoinResult("unknown_link")
            referrer = await self.session.get(CustomerProfile, link.referrer_profile_id)
            program = await self.session.scalar(select(DiscountProgram).where(DiscountProgram.group_id == group.id))
            if referrer is None or program is None:
                return JoinResult("invalid_referrer")
            if referrer.telegram_user_id == invitee_tg_id:
                return JoinResult("self_referral")
            before = referrer.discount_bp
            applied = min(program.bonus_per_referral_bp, max(0, program.max_discount_bp - before))
            referrer.discount_bp = before + applied
            self.session.add(ReferralReward(group_id=group.id, referrer_profile_id=referrer.id,
                invitee_telegram_user_id=invitee_tg_id, first_membership_id=first.id,
                requested_bonus_bp=program.bonus_per_referral_bp, applied_bonus_bp=applied,
                discount_before_bp=before, discount_after_bp=referrer.discount_bp))
            if applied:
                self.session.add(OutboxMessage(telegram_user_id=referrer.telegram_user_id,
                    message_type="discount_increased",
                    text=f"Ваша скидка увеличена до {referrer.discount_bp / 100:.2f}%"))
            return JoinResult("rewarded", referrer.telegram_user_id, applied)

    async def record_leave(self, *, update_id: int, chat_id: int, telegram_user_id: int,
                           occurred_at: datetime) -> bool:
        """Сохраняет наблюдаемый выход, не влияющий на ранее начисленную скидку."""
        group = await self.session.scalar(select(TelegramGroup).where(
            TelegramGroup.telegram_chat_id == chat_id))
        if group is None:
            return False
        self.session.add(MembershipEvent(group_id=group.id, telegram_update_id=update_id,
            telegram_user_id=telegram_user_id, event_type="left", occurred_at=occurred_at))
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            return False
        return True

    async def accept_consent(self, telegram_user_id: int, policy_version: str) -> None:
        """Сохраняет минимальный факт принятия политики без профиля Telegram."""
        from app.models import Consent
        self.session.add(Consent(telegram_user_id=telegram_user_id, policy_version=policy_version))
        await self.session.commit()

    async def delete_customer_data(self, telegram_user_id: int) -> int:
        """Деактивирует профили; аудит сохраняется до окончания срока хранения."""
        profiles = (await self.session.scalars(select(CustomerProfile).where(
            CustomerProfile.telegram_user_id == telegram_user_id))).all()
        for profile in profiles:
            profile.is_active = False
        await self.session.commit()
        return len(profiles)
