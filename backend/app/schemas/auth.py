from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    # 身份命名空间；老客户端不传按 default（兼容 school/mfg 存量）
    application: str = Field(default="default", pattern="^(school|mfg|finance|default)$")


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    refresh_token: str


class PublicKeyResponse(BaseModel):
    keys: list[dict]
