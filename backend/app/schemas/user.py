from pydantic import BaseModel, EmailStr, Field
from typing import Optional
import uuid
from datetime import datetime


class UserRegisterRequest(BaseModel):
    email: EmailStr
    password: str
    display_name: str
    phone: str = Field(..., min_length=5, max_length=32)  # 注册必填，暂不验证（B3）
    org: Optional[str] = Field(default=None, max_length=128)
    application: str = Field(default="default", pattern="^(school|mfg|finance|default)$")
    tenant_id: Optional[str] = None


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    phone: Optional[str] = None
    org: Optional[str] = None
    tenant_id: Optional[str]
    products: list
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}
