from datetime import UTC, datetime

import pytest

from app.services import ReferralService
from app.bot import profile_card_image


async def prepared(session):
    service = ReferralService(session)
    business = await service.create_business(100, "Тест")
    group = await service.connect_group(business.id, -100500, "Группа")
    referrer = await service.create_profile(group.id, 101)
    await service.save_referral_link(group.id, referrer.id, "https://t.me/+test")
    return service, group, referrer


@pytest.mark.asyncio
async def test_first_join_increases_discount_by_one_bp(session):
    service, group, referrer = await prepared(session)
    result = await service.confirm_join(update_id=1, chat_id=-100500, invitee_tg_id=102,
        invite_link="https://t.me/+test", occurred_at=datetime.now(UTC))
    assert result.status == "rewarded"
    assert result.applied_bonus_bp == 1
    profile = await service.create_profile(group.id, 101)
    assert profile.discount_bp == 301


@pytest.mark.asyncio
async def test_self_referral_is_rejected(session):
    service, _, _ = await prepared(session)
    result = await service.confirm_join(update_id=2, chat_id=-100500, invitee_tg_id=101,
        invite_link="https://t.me/+test", occurred_at=datetime.now(UTC))
    assert result.status == "self_referral"


@pytest.mark.asyncio
async def test_repeat_join_has_no_bonus(session):
    service, _, _ = await prepared(session)
    one = await service.confirm_join(update_id=3, chat_id=-100500, invitee_tg_id=102,
        invite_link="https://t.me/+test", occurred_at=datetime.now(UTC))
    two = await service.confirm_join(update_id=4, chat_id=-100500, invitee_tg_id=102,
        invite_link="https://t.me/+test", occurred_at=datetime.now(UTC))
    assert one.status == "rewarded"
    assert two.status == "not_first_join"


@pytest.mark.asyncio
async def test_cap_limits_applied_bonus(session):
    service, group, referrer = await prepared(session)
    await service.configure_program(group.id, 300, 5, 302)
    result = await service.confirm_join(update_id=5, chat_id=-100500, invitee_tg_id=102,
        invite_link="https://t.me/+test", occurred_at=datetime.now(UTC))
    assert result.applied_bonus_bp == 2
    assert (await service.create_profile(group.id, referrer.telegram_user_id)).discount_bp == 302


@pytest.mark.asyncio
async def test_cabinet_contains_direct_invitation_count(session):
    service, group, referrer = await prepared(session)
    await service.confirm_join(update_id=6, chat_id=-100500, invitee_tg_id=102,
        invite_link="https://t.me/+test", occurred_at=datetime.now(UTC))
    cabinet = await service.cabinet_data(group.id, referrer.telegram_user_id)
    assert cabinet.discount_bp == 301
    assert cabinet.initial_discount_bp == 300
    assert cabinet.max_discount_bp == 2000
    assert cabinet.invitations_count == 1


@pytest.mark.asyncio
async def test_group_gets_isolated_content_settings(session):
    service, group, _ = await prepared(session)
    content = await service.content_settings(group.id)
    assert content.group_id == group.id
    assert content.promoted_resource == "@MBTI_testing_bot"
    assert content.posts_per_day == 1


@pytest.mark.asyncio
async def test_group_creator_can_reclaim_existing_group(session):
    service = ReferralService(session)
    old_business = await service.create_business(100, "Старый бизнес")
    group = await service.connect_group(old_business.id, -100700, "Старая группа")

    with pytest.raises(PermissionError):
        await service.connect_group_by_telegram_owner(200, -100700, "Новая группа")

    claimed = await service.connect_group_by_telegram_owner(
        200, -100700, "Новая группа", allow_reassign=True)

    assert claimed.id == group.id
    assert claimed.title == "Новая группа"
    assert (await service.owned_groups(200))[0].id == group.id
    assert await service.configure_program(group.id, 1000, 1, 2000)


@pytest.mark.asyncio
async def test_cleanup_removes_only_empty_businesses(session):
    service = ReferralService(session)
    connected_business = await service.create_business(300, "С группой")
    await service.connect_group(connected_business.id, -100800, "Группа")
    await service.create_business(300, "Пустой")

    assert await service.delete_empty_businesses(300) == 1
    assert len(await service.owned_groups(300)) == 1


@pytest.mark.asyncio
async def test_supergroup_id_is_supported(session):
    service = ReferralService(session)
    business = await service.create_business(400, "Тест")
    group = await service.connect_group(business.id, -1005632901992, "Супергруппа")

    assert group.telegram_chat_id == -1005632901992


def test_profile_card_is_png():
    image = profile_card_image(301, 1, 2000)
    assert image.startswith(b"\x89PNG")
