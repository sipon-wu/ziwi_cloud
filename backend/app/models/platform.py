import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import String, Boolean, DateTime, ForeignKey, Text, Integer, Index, Enum as SAEnum, UniqueConstraint
from sqlalchemy import UUID, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
import enum

from app.models.user import Base


class PlatformRole(str, enum.Enum):
    """平台角色枚举"""
    SUPER_ADMIN = "super_admin"
    OPERATOR = "operator"       # 运营
    SALES = "sales"             # 销售
    DEVOPS = "devops"           # 运维
    FINANCE = "finance"         # 财务
    IMPLEMENTATION = "implementation"  # 实施（留位）


class PlatformUser(Base):
    """平台运营人员账号（与 User 表独立）"""
    __tablename__ = "platform_users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # PlatformRole value
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 平台账号强制下线：改密/重置 +1，JWT 携带该版本；deps 校验不匹配即 401
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # 业务线多选: JSON ["education", "manufacturing", ...]
    business_lines = mapped_column(JSON, default=list, nullable=False)

    # 销售专属：区域层级
    region: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)       # 大区
    region_province: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)  # 省
    region_city: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)      # 市

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "email": self.email,
            "display_name": self.display_name,
            "role": self.role,
            "phone": self.phone,
            "is_active": self.is_active,
            "token_version": self.token_version,
            "business_lines": self.business_lines,
            "region": self.region,
            "region_province": self.region_province,
            "region_city": self.region_city,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class BusinessLine(Base):
    """业务线字典表（知微教育、知微智造…可扩展）"""
    __tablename__ = "business_lines"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # education / manufacturing
    name: Mapped[str] = mapped_column(String(64), nullable=False)   # 知微教育 / 知微智造
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "is_active": self.is_active,
            "sort_order": self.sort_order,
        }


class LicenseTicket(Base):
    """License 工单：新增 / 续期 的审批流"""
    __tablename__ = "license_tickets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # 工单号（可读）：LIC-202607-XXXX
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)

    # 关联信息
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tenant_name: Mapped[str] = mapped_column(String(128), nullable=False)
    product: Mapped[str] = mapped_column(String(32), nullable=False, default="school")

    # 工单类型：new / renewal
    ticket_type: Mapped[str] = mapped_column(String(16), nullable=False)

    # 原 License 信息（续期时）
    current_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # 申请的 License 信息
    requested_issued_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    requested_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    requested_status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")

    # SaaS 客户维度（技术方案 v1.2 §0.5.2：tier + seats + deploy_mode）
    tier: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)   # basic / pro / flagship
    seats: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)     # 席位/学校数上限
    # 账套数上限：全档位默认 10（5 主体×2 账套），非收费维度；0=禁用（fail-closed）
    max_account_sets: Mapped[int] = mapped_column(
        Integer, nullable=False, default=10, server_default="10"
    )
    deploy_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="saas")  # saas / private

    # 域名绑定（离线证 domain claim 的唯一来源）；None = 不写 domain，即不做域名绑定
    domain: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # 私有化离线验签 license key（最近一次签发的 RS256 签名串，实例本地用 cloud 公钥验签）
    license_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    license_key_issued_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # 工单状态: pending / paid / approved / rejected / completed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")

    # 工单流程参与人
    applicant_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id"), nullable=True
    )  # 销售/租户管理员 发起
    assignee_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id"), nullable=True
    )  # 指派的销售
    approver_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id"), nullable=True
    )  # 运营审批人
    finance_confirm_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id"), nullable=True
    )  # 财务确认人

    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    remarks: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "ticket_no": self.ticket_no,
            "tenant_id": self.tenant_id,
            "tenant_name": self.tenant_name,
            "product": self.product,
            "ticket_type": self.ticket_type,
            "current_expires_at": self.current_expires_at.isoformat() if self.current_expires_at else None,
            "requested_issued_at": self.requested_issued_at.isoformat() if self.requested_issued_at else None,
            "requested_expires_at": self.requested_expires_at.isoformat() if self.requested_expires_at else None,
            "requested_status": self.requested_status,
            "tier": self.tier,
            "seats": self.seats,
            "max_account_sets": self.max_account_sets,
            "deploy_mode": self.deploy_mode,
            "domain": self.domain,
            "has_license_key": bool(self.license_key),
            "license_key_issued_at": self.license_key_issued_at.isoformat() if self.license_key_issued_at else None,
            "status": self.status,
            "applicant_id": str(self.applicant_id) if self.applicant_id else None,
            "assignee_id": str(self.assignee_id) if self.assignee_id else None,
            "approver_id": str(self.approver_id) if self.approver_id else None,
            "finance_confirm_by": str(self.finance_confirm_by) if self.finance_confirm_by else None,
            "paid_at": self.paid_at.isoformat() if self.paid_at else None,
            "approved_at": self.approved_at.isoformat() if self.approved_at else None,
            "remarks": self.remarks,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class UserLicense(Base):
    """用户 license（免费签发 / 订阅升级共用同一 license_id）。

    与 license_tickets 分离：工单是运营审批流，本表是用户自动发放的 license 主数据。
    """
    __tablename__ = "user_licenses"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, unique=True, index=True
    )
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default="free")
    max_account_sets: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    ai_free_quota_monthly: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    modules_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    license_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict:
        return {
            "license_id": str(self.id),
            "user_id": str(self.user_id),
            "tenant_id": self.tenant_id,
            "tier": self.tier,
            "max_account_sets": self.max_account_sets,
            "ai_free_quota_monthly": self.ai_free_quota_monthly,
            "modules_version": self.modules_version,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "revoked": self.revoked,
            "license_key": self.license_key,
            "issued_at": self.issued_at.isoformat() if self.issued_at else None,
        }




class LoginAttempt(Base):
    """登录失败计数（P1-1，多实例安全的窗口计数）。"""
    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application: Mapped[str] = mapped_column(String(32), nullable=False, default="default")
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    # 窗口号 = epoch_seconds // window_seconds，避免时间窗口唯一约束无法表达
    window_start: Mapped[int] = mapped_column(Integer, nullable=False)
    fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        UniqueConstraint("application", "email", "window_start", name="uq_login_attempt_window"),
    )


class LoginAudit(Base):
    """登录审计：谁、何时、从哪 IP、成功与否（B1b）。"""
    __tablename__ = "login_audits"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    application: Mapped[str] = mapped_column(String(32), nullable=False, default="default", index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    account_type: Mapped[str] = mapped_column(String(16), nullable=False, default="tenant")  # tenant / platform
    result: Mapped[str] = mapped_column(String(8), nullable=False)  # success / fail
    fail_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )

    __table_args__ = (
        Index("ix_login_audits_app_email_created", "application", "email", "created_at"),
    )

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "user_id": str(self.user_id) if self.user_id else None,
            "application": self.application,
            "email": self.email,
            "account_type": self.account_type,
            "result": self.result,
            "fail_reason": self.fail_reason,
            "ip": self.ip,
            "user_agent": self.user_agent,
            "session_id": self.session_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class MailSettings(Base):
    """cloud 事务邮件设置（仅一条记录，授权码 Fernet 加密落库，永不回明文）。"""
    __tablename__ = "mail_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    smtp_host: Mapped[str] = mapped_column(String(255), nullable=False, default="smtp.exmail.qq.com")
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=465)
    smtp_user: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    password_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Fernet token，不含明文
    from_address: Mapped[str] = mapped_column(String(255), nullable=False, default="xw@ziwi.cn")
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("platform_users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc)
    )

    def to_dict(self) -> dict:
        return {
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "smtp_user": self.smtp_user,
            # 固定打码，永不返回明文/密文
            "password_masked": "••••••••" if self.password_enc else "",
            "from_address": self.from_address,
            "configured": bool(self.password_enc),
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class VerificationCode(Base):
    """邮箱/短信验证码：只存哈希，一次性使用，10 分钟有效。"""
    __tablename__ = "verification_codes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account: Mapped[str] = mapped_column(String(255), nullable=False, index=True)  # lower 归一化
    channel: Mapped[str] = mapped_column(String(16), nullable=False)  # email | sms
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)  # register | reset | login
    code_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    request_ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_vc_ip_created", "request_ip", "created_at"),
    )


class InstanceHeartbeat(Base):
    """私有化实例心跳上报记录（通用：任何持 cloud 签发 license key 的实例均可上报）。

    身份自证：实例 POST 自己的 license_key，cloud 用 RS256 公钥验签通过即确认 tenant，
    无需预注册平台账号。同一 (tenant_id, instance_domain) 仅保留最新一条。
    """
    __tablename__ = "instance_heartbeats"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    instance_domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    product: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # 派生自 license key 验签，用于审计
    license_ticket_no: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        # 保证 (tenant_id, instance_domain) 唯一，便于 upsert
        UniqueConstraint("tenant_id", "instance_domain", name="uq_heartbeat_tenant_domain"),
    )
