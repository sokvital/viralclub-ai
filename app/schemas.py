from pydantic import BaseModel, Field


class BusinessCreate(BaseModel):
    owner_telegram_user_id: int
    name: str = Field(min_length=1, max_length=120)


class GroupCreate(BaseModel):
    telegram_chat_id: int
    title: str = ""


class ProgramUpdate(BaseModel):
    initial_discount_bp: int = Field(ge=0)
    bonus_per_referral_bp: int = Field(ge=0)
    max_discount_bp: int = Field(ge=0)
