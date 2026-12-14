import uuid
from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Entrepreneur(Base):
    __tablename__ = "entrepreneurs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    api_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Business(Base):
    __tablename__ = "businesses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_id: Mapped[str] = mapped_column(ForeignKey("entrepreneurs.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class TelegramGroup(Base):
    __tablename__ = "telegram_groups"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    business_id: Mapped[str] = mapped_column(ForeignKey("businesses.id"), index=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DiscountProgram(Base):
    __tablename__ = "discount_programs"
    __table_args__ = (CheckConstraint("initial_discount_bp >= 0 AND bonus_per_referral_bp >= 0 AND max_discount_bp >= initial_discount_bp"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"), unique=True)
    initial_discount_bp: Mapped[int] = mapped_column(Integer, default=300)
    bonus_per_referral_bp: Mapped[int] = mapped_column(Integer, default=1)
    max_discount_bp: Mapped[int] = mapped_column(Integer, default=2000)


class Consent(Base):
    __tablename__ = "consents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    policy_version: Mapped[str] = mapped_column(String(32))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CustomerProfile(Base):
    __tablename__ = "customer_profiles"
    __table_args__ = (UniqueConstraint("group_id", "telegram_user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"), index=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    discount_bp: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ReferralLink(Base):
    __tablename__ = "referral_links"
    __table_args__ = (UniqueConstraint("group_id", "referrer_profile_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"), index=True)
    referrer_profile_id: Mapped[str] = mapped_column(ForeignKey("customer_profiles.id"), index=True)
    telegram_invite_link: Mapped[str] = mapped_column(String(512), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MembershipEvent(Base):
    __tablename__ = "membership_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"), index=True)
    telegram_update_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    event_type: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FirstMembership(Base):
    __tablename__ = "first_memberships"
    __table_args__ = (UniqueConstraint("group_id", "telegram_user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    joined_event_id: Mapped[str] = mapped_column(ForeignKey("membership_events.id"), unique=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ReferralReward(Base):
    __tablename__ = "referral_rewards"
    __table_args__ = (UniqueConstraint("group_id", "invitee_telegram_user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"))
    referrer_profile_id: Mapped[str] = mapped_column(ForeignKey("customer_profiles.id"))
    invitee_telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    first_membership_id: Mapped[str] = mapped_column(ForeignKey("first_memberships.id"), unique=True)
    requested_bonus_bp: Mapped[int] = mapped_column(Integer)
    applied_bonus_bp: Mapped[int] = mapped_column(Integer)
    discount_before_bp: Mapped[int] = mapped_column(Integer)
    discount_after_bp: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class OutboxMessage(Base):
    __tablename__ = "outbox_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    message_type: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


DEFAULT_CONTENT_PROMPT = (
    "Ты редактор образовательного Telegram-канала для старшеклассников и абитуриентов. "
    "Напиши полезный, дружелюбный и точный пост о самоопределении перед выбором университета "
    "и специальности. MBTI можно упоминать только как инструмент саморефлексии, но не как "
    "научный диагноз или единственный способ выбрать карьеру. Предложи практические шаги: "
    "изучить программы вузов, попробовать короткие проекты и поговорить с карьерным консультантом. "
    "Обязательно укажи ресурс {resource}, объясни его практическую пользу и пригласи перейти в него. "
    "Если ресурс связан с MBTI, напомни: пройти тест можно с накопленной скидкой участника. "
    "Не собирай персональные данные и не добавляй хэштеги."
)


class ContentSettings(Base):
    __tablename__ = "content_settings"
    __table_args__ = (
        CheckConstraint("posts_per_day >= 1 AND posts_per_day <= 6"),
        CheckConstraint("first_publish_hour >= 0 AND first_publish_hour <= 23"),
        CheckConstraint("post_max_chars >= 300 AND post_max_chars <= 4000"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"), unique=True, index=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    posts_per_day: Mapped[int] = mapped_column(Integer, default=1)
    first_publish_hour: Mapped[int] = mapped_column(Integer, default=10)
    post_max_chars: Mapped[int] = mapped_column(Integer, default=1200)
    prompt: Mapped[str] = mapped_column(String(4000), default=DEFAULT_CONTENT_PROMPT)
    promoted_resource: Mapped[str] = mapped_column(String(128), default="@MBTI_testing_bot")
    keywords: Mapped[str] = mapped_column(String(500), default="MBTI, выбор профессии, университет, специальность")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ContentPublication(Base):
    __tablename__ = "content_publications"
    __table_args__ = (UniqueConstraint("group_id", "slot_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("telegram_groups.id"), index=True)
    slot_key: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AIModelCatalogCache(Base):
    """Ежедневный снимок подходящих бесплатных моделей из каталога OpenRouter."""
    __tablename__ = "ai_model_catalog_cache"
    cache_day: Mapped[str] = mapped_column(String(10), primary_key=True)
    model_ids_json: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
