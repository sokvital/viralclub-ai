from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import CustomerProfile, TelegramGroup
from app.schemas import BusinessCreate, GroupCreate, ProgramUpdate
from app.services import ReferralService
from app.telegram_gateway import verify_bot_can_invite

router = APIRouter(prefix="/api/v1")


@router.post("/businesses")
async def create_business(payload: BusinessCreate, session: AsyncSession = Depends(get_session)) -> dict:
    service = ReferralService(session)
    business = await service.create_business(payload.owner_telegram_user_id, payload.name)
    token = await service.issue_api_token(payload.owner_telegram_user_id)
    return {"id": business.id, "name": business.name, "api_key": token}


@router.post("/businesses/{business_id}/groups")
async def connect_group(business_id: str, payload: GroupCreate, api_key: str = Header(alias="X-API-Key"),
                        session: AsyncSession = Depends(get_session)) -> dict:
    if not await ReferralService(session).business_owned_by_token(business_id, api_key):
        raise HTTPException(403, "Нет доступа к бизнесу")
    if not await verify_bot_can_invite(payload.telegram_chat_id):
        raise HTTPException(422, "Бот не администратор группы или у него нет права приглашать пользователей")
    try:
        group = await ReferralService(session).connect_group(business_id, payload.telegram_chat_id, payload.title)
    except Exception as exc:
        raise HTTPException(409, "Группа уже подключена") from exc
    return {"id": group.id, "telegram_chat_id": group.telegram_chat_id}


@router.put("/groups/{group_id}/program")
async def update_program(group_id: str, payload: ProgramUpdate, api_key: str = Header(alias="X-API-Key"),
                         session: AsyncSession = Depends(get_session)) -> dict:
    if not await ReferralService(session).group_owned_by_token(group_id, api_key):
        raise HTTPException(403, "Нет доступа к группе")
    try:
        program = await ReferralService(session).configure_program(
            group_id, payload.initial_discount_bp, payload.bonus_per_referral_bp, payload.max_discount_bp)
    except (ValueError, LookupError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"initial_discount_bp": program.initial_discount_bp, "bonus_per_referral_bp": program.bonus_per_referral_bp,
            "max_discount_bp": program.max_discount_bp}


@router.get("/groups/{group_id}/customers/{telegram_user_id}")
async def customer_cabinet(group_id: str, telegram_user_id: int, api_key: str = Header(alias="X-API-Key"),
                           session: AsyncSession = Depends(get_session)) -> dict:
    if not await ReferralService(session).group_owned_by_token(group_id, api_key):
        raise HTTPException(403, "Нет доступа к группе")
    profile = await session.scalar(select(CustomerProfile).where(CustomerProfile.group_id == group_id,
        CustomerProfile.telegram_user_id == telegram_user_id))
    if profile is None:
        raise HTTPException(404, "Профиль не найден")
    return {"discount_bp": profile.discount_bp, "is_active": profile.is_active}


@router.post("/groups/{group_id}/deactivate")
async def deactivate_group(group_id: str, api_key: str = Header(alias="X-API-Key"),
                           session: AsyncSession = Depends(get_session)) -> dict:
    if not await ReferralService(session).group_owned_by_token(group_id, api_key):
        raise HTTPException(403, "Нет доступа к группе")
    group = await session.get(TelegramGroup, group_id)
    if group is None:
        raise HTTPException(404, "Группа не найдена")
    group.is_active = False
    await session.commit()
    return {"is_active": False}


@router.post("/customers/{telegram_user_id}/consent")
async def accept_consent(telegram_user_id: int, session: AsyncSession = Depends(get_session)) -> dict:
    await ReferralService(session).accept_consent(telegram_user_id, "v1")
    return {"accepted": True}


@router.delete("/customers/{telegram_user_id}")
async def delete_customer(telegram_user_id: int, session: AsyncSession = Depends(get_session)) -> dict:
    count = await ReferralService(session).delete_customer_data(telegram_user_id)
    return {"deactivated_profiles": count}
