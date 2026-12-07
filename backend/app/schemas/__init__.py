from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, Field


# ============================================================
# Platform User
# ============================================================

class PlatformUserCreate(BaseModel):
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    display_name: str = Field(..., max_length=64)
    role: str = Field(...)  # super_admin / operator / sales / devops / finance / implementation
    phone: Optional[str] = None
    business_lines: list[str] = Field(default_factory=list)
    region: Optional[str] = None
    region_province: Optional[str] = None
    region_city: Optional[str] = None


class PlatformUserUpdate(BaseModel):
    display_name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None
    business_lines: Optional[list[str]] = None
    region: Optional[str] = None
    region_province: Optional[str] = None
    region_city: Optional[str] = None


class PlatformUserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    role: str
    phone: Optional[str] = None
    is_active: bool
    business_lines: list[str]
    region: Optional[str] = None
    region_province: Optional[str] = None
    region_city: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class PlatformPasswordReset(BaseModel):
    """超管重置任意账号密码（按邮箱定位：平台账号优先，其次租户账号）"""
    email: str = Field(..., max_length=255)
    new_password: str = Field(..., min_length=8, max_length=128)
    # B1 隔离后同邮箱可能多 namespace；指定则精确匹配，不指定时命中多条会返回 409
    application: Optional[str] = Field(default=None, pattern="^(school|mfg|finance|default)$")


class PasswordResetResponse(BaseModel):
    account_type: str  # platform / tenant
    email: str
    display_name: str


# ============================================================
# Business Line
# ============================================================

class BusinessLineCreate(BaseModel):
    id: str = Field(..., max_length=32)
    name: str = Field(..., max_length=64)
    description: Optional[str] = None
    sort_order: int = 0


class BusinessLineResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    is_active: bool
    sort_order: int


# ============================================================
# Auth
# ============================================================

class PlatformLoginRequest(BaseModel):
    email: str
    password: str


class PlatformLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: PlatformUserResponse


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


class VerificationCodeSend(BaseModel):
    account: str = Field(..., max_length=255)
    channel: str = Field(default="email", pattern="^(email|sms)$")
    purpose: str = Field(default="reset", pattern="^(register|reset|login)$")


class VerificationCodeVerify(BaseModel):
    account: str = Field(..., max_length=255)
    code: str = Field(..., min_length=6, max_length=6)
    purpose: str = Field(default="reset", pattern="^(register|reset|login)$")


class PasswordResetByCode(BaseModel):
    account: str = Field(..., max_length=255)
    reset_token: str
    new_password: str = Field(..., min_length=8, max_length=128)


# ============================================================
# License Ticket
# ============================================================

class LicenseTicketCreate(BaseModel):
    tenant_id: str = Field(..., max_length=64)
    tenant_name: str = Field(..., max_length=128)
    product: str = Field(default="school", max_length=32)
    ticket_type: str = Field(...)  # new / renewal
    current_expires_at: Optional[datetime] = None
    requested_issued_at: Optional[datetime] = None
    requested_expires_at: datetime
    requested_status: str = Field(default="active", max_length=16)
    tier: Optional[str] = Field(default=None, max_length=32)       # basic / pro / flagship
    seats: Optional[int] = Field(default=None, ge=1)               # 席位/学校数上限
    max_account_sets: int = Field(default=10, ge=0)                # 账套数上限，0=禁用
    deploy_mode: str = Field(default="saas", pattern="^(saas|private)$")
    domain: Optional[str] = Field(default=None, max_length=255)  # 离线证域名绑定；空=不绑定
    remarks: Optional[str] = None


class MailSettingsUpdate(BaseModel):
    """邮件设置（授权码为空表示保留原值，返回永不带明文）"""
    smtp_host: str = Field(default="smtp.exmail.qq.com", max_length=255)
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_user: str = Field(..., max_length=255)
    password: str = Field(default="", max_length=255)
    from_address: str = Field(default="xw@ziwi.cn", max_length=255)


class MailSettingsResponse(BaseModel):
    smtp_host: str
    smtp_port: int
    smtp_user: str
    password_masked: str
    from_address: str
    configured: bool
    updated_at: Optional[str] = None


class MailTestRequest(BaseModel):
    to: str = Field(..., max_length=255)
    # 测试发信用当前表单值（可选），不落库；password 明文只在内存中
    smtp_host: Optional[str] = None
    smtp_port: Optional[int] = None
    smtp_user: Optional[str] = None
    password: Optional[str] = None
    from_address: Optional[str] = None


class LicenseTicketApprove(BaseModel):
    remarks: Optional[str] = None


class LicenseRenewRequest(BaseModel):
    """License 续期（技术方案 v1.2 §0.5.2：私有化/SaaS 客户订阅续期制）"""
    tenant_id: str = Field(..., max_length=64)
    product: str = Field(default="school", max_length=32)
    new_expires_at: datetime
    remarks: Optional[str] = None


class LicenseKeyResponse(BaseModel):
    """离线验签 license key 签发结果"""
    ticket_id: str
    ticket_no: str
    tenant_id: str
    license_key: str
    expires_at: Optional[str] = None
    issued_at: Optional[str] = None


class LicenseKeyVerifyRequest(BaseModel):
    license_key: str


class LicenseKeyVerifyResponse(BaseModel):
    valid: bool
    claims: Optional[dict] = None
    error: Optional[str] = None


class LicenseCurrentResponse(BaseModel):
    license_id: str
    tier: str
    max_account_sets: int
    ai_free_quota_monthly: int
    modules_version: int
    expires_at: str
    revoked: bool
    license_key: Optional[str] = None


class LicenseUpgradeRequest(BaseModel):
    license_id: str
    tier: str = Field(..., max_length=32)
    ai_free_quota_monthly: int = Field(..., ge=0)
    expires_at: datetime


class LicenseIssueFreeRequest(BaseModel):
    """issue-free 请求：目标租户账号邮箱（幂等键 = 该邮箱对应的 users.id）"""
    email: str = Field(..., max_length=255)


class LicenseActivateRequest(BaseModel):
    """微会计单机版在线激活（license_key 自证，无需平台 token）"""
    license_key: str
    product: str = Field(default="finance", max_length=32)


class LicenseActivateResponse(BaseModel):
    valid: bool
    tenant_id: Optional[str] = None
    ticket_no: Optional[str] = None
    product: Optional[str] = None
    modules: list[str] = Field(default_factory=list)
    modules_version: int = 0
    tier: Optional[str] = None
    seats: Optional[int] = None
    max_account_sets: int = 10
    expires_at: Optional[str] = None
    status: Optional[str] = None
    revoked: bool = False
    grace_until: Optional[str] = None
    server_time: Optional[str] = None


class LicenseTicketResponse(BaseModel):
    id: str
    ticket_no: str
    tenant_id: str
    tenant_name: str
    product: str
    ticket_type: str
    current_expires_at: Optional[str] = None
    requested_issued_at: Optional[str] = None
    requested_expires_at: Optional[str] = None
    requested_status: str
    tier: Optional[str] = None
    seats: Optional[int] = None
    max_account_sets: int = 10
    deploy_mode: str = "saas"
    domain: Optional[str] = None
    has_license_key: bool = False
    license_key_issued_at: Optional[str] = None
    status: str
    applicant_id: Optional[str] = None
    assignee_id: Optional[str] = None
    approver_id: Optional[str] = None
    finance_confirm_by: Optional[str] = None
    paid_at: Optional[str] = None
    approved_at: Optional[str] = None
    remarks: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
