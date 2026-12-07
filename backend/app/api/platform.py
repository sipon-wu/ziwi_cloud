"""Platform management API: accounts, licenses, tickets."""

import logging
import uuid
from typing import Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.config import settings
from app.models.platform import PlatformRole
from app.models.user import User
from app.schemas import (
    PlatformUserCreate, PlatformUserUpdate, PlatformUserResponse,
    PlatformPasswordReset, PasswordResetResponse,
    PlatformLoginRequest, PlatformLoginResponse,
    BusinessLineCreate, BusinessLineResponse,
    LicenseTicketCreate, LicenseTicketApprove, LicenseTicketResponse,
    LicenseRenewRequest, LicenseKeyResponse,
    LicenseKeyVerifyRequest, LicenseKeyVerifyResponse,
    LicenseActivateRequest, LicenseActivateResponse,
    LicenseCurrentResponse, LicenseUpgradeRequest,
    LicenseIssueFreeRequest,
    MailSettingsUpdate, MailSettingsResponse, MailTestRequest,
)
from app.services.platform_service import (
    create_platform_user, get_platform_user, get_platform_user_by_email,
    list_platform_users, update_platform_user, reset_password_by_email,
    authenticate_platform_user,
    generate_platform_token,
    create_business_line, list_business_lines,
    create_license_ticket, list_license_tickets, approve_license_ticket,
    reject_license_ticket, get_license_ticket,
    renew_license, issue_license_key,
    finance_confirm_ticket, list_private_instances,
    get_platform_stats, record_heartbeat, get_heartbeat_map,
    activate_license,
)
from app.services.license_service import (
    issue_free_license, get_current_license, upgrade_license,
)
from app.api.deps import get_current_tenant_user, TenantContext, require_token
from app.services.audit_service import record_login, list_login_audits
from app.services.login_limit_service import (
    MAX_FAILS, clear_failures, lock_state, record_failure,
)
from app.services.mail_service import (
    MailConfigError, get_mail_settings, save_mail_settings, send_mail,
)
from app.api.deps import get_current_platform_user

router = APIRouter(prefix="/api/v1/platform", tags=["platform"])

logger = logging.getLogger(__name__)


# ============================================================
# Auth
# ============================================================

@router.post("/login", response_model=PlatformLoginResponse)
async def platform_login(
    body: PlatformLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """平台用户登录（运营/销售/运维/财务）"""
    locked, remain = await lock_state(db, application="default", email=body.email)
    if locked:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail={"code": "ACCOUNT_LOCKED", "message": f"失败次数过多，请 {remain} 秒后再试"},
        )
    user = await authenticate_platform_user(db, body.email, body.password)
    if not user:
        cnt = await record_failure(db, application="default", email=body.email)
        await record_login(
            db, email=body.email, application="default", account_type="platform",
            result="fail", fail_reason="AUTH_FAILED", request=request,
        )
        if cnt >= MAX_FAILS:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail={"code": "ACCOUNT_LOCKED", "message": "失败次数过多，请 15 分钟后再试"},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="邮箱或密码错误",
        )
    await clear_failures(db, application="default", email=body.email)
    await record_login(
        db, email=body.email, application="default", account_type="platform",
        result="success", user_id=user.id, request=request,
    )
    token = generate_platform_token(user)
    return PlatformLoginResponse(
        access_token=token,
        user=PlatformUserResponse(**user.to_dict()),
    )


@router.get("/me", response_model=PlatformUserResponse)
async def platform_me(
    current_user=Depends(get_current_platform_user),
):
    """获取当前登录的平台用户信息"""
    return PlatformUserResponse(**current_user.to_dict())


@router.get("/stats")
async def platform_stats(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """超管看板运营数据统计（全量工单 + Token 购销实时/分时）。"""
    if current_user.role not in [PlatformRole.SUPER_ADMIN.value, PlatformRole.OPERATOR.value]:
        raise HTTPException(status_code=403, detail="无权查看")
    data = await get_platform_stats(db)
    return {"data": data}


# ============================================================
# Super Admin: Platform User Management
# ============================================================

@router.post("/users", response_model=PlatformUserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: PlatformUserCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """创建平台账号（仅超级管理员）"""
    if current_user.role != PlatformRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="仅超级管理员可创建账号")

    # 检查邮箱是否已存在
    existing = await get_platform_user_by_email(db, body.email)
    if existing:
        raise HTTPException(status_code=409, detail="邮箱已被使用")

    user = await create_platform_user(db, body.model_dump())
    return PlatformUserResponse(**user.to_dict())


@router.get("/users")
async def list_users(
    role: Optional[str] = None,
    active_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """列出平台账号（仅超级管理员和运营可查看），统一包裹 {data:[...]}；默认含停用账号以便恢复"""
    if current_user.role not in [PlatformRole.SUPER_ADMIN.value, PlatformRole.OPERATOR.value]:
        raise HTTPException(status_code=403, detail="无权查看")
    users = await list_platform_users(db, role=role, active_only=active_only)
    return {"data": [PlatformUserResponse(**u.to_dict()) for u in users]}


@router.get("/users/{user_id}", response_model=PlatformUserResponse)
async def get_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """获取单个平台账号详情"""
    if current_user.role not in [PlatformRole.SUPER_ADMIN.value, PlatformRole.OPERATOR.value]:
        raise HTTPException(status_code=403, detail="无权查看")
    user = await get_platform_user(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="账号不存在")
    return PlatformUserResponse(**user.to_dict())


@router.patch("/users/{user_id}", response_model=PlatformUserResponse)
async def update_user(
    user_id: str,
    body: PlatformUserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """更新平台账号（仅超级管理员）"""
    if current_user.role != PlatformRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="仅超级管理员可修改账号")
    user = await update_platform_user(db, user_id, body.model_dump(exclude_none=True))
    if not user:
        raise HTTPException(status_code=404, detail="账号不存在")
    return PlatformUserResponse(**user.to_dict())


@router.post("/password-reset", response_model=PasswordResetResponse)
async def reset_password(
    body: PlatformPasswordReset,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """重置任意账号密码（仅超级管理员）。

    按邮箱定位：先匹配平台账号（platform_users），未命中再匹配租户账号（users）。
    这是超管协助他人找回密码的唯一在线入口（cloud 无 forget-password / SMTP）。
    注意：只改 password_hash，目标账号已签发的 access token 自然过期（≤30min）才失效。
    """
    if current_user.role != PlatformRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="仅超级管理员可重置密码")
    try:
        target = await reset_password_by_email(
            db, body.email, body.new_password, body.application
        )
    except ValueError as e:
        msg = str(e)
        if msg.startswith("AMBIGUOUS_EMAIL"):
            raise HTTPException(
                status_code=409,
                detail={"code": "AMBIGUOUS_EMAIL",
                        "message": "该邮箱在多个产品线存在账号，请指定 application 后重试"},
            )
        raise
    if not target:
        raise HTTPException(status_code=404, detail="账号不存在（平台账号与租户账号均未命中该邮箱）")
    logger.warning(
        "PASSWORD_RESET by=%s role=%s target=%s type=%s tenant=%s",
        current_user.email, current_user.role, target["email"],
        target["account_type"], target.get("tenant_id"),
    )
    return PasswordResetResponse(
        account_type=target["account_type"],
        email=target["email"],
        display_name=target["display_name"],
    )


# ============================================================
# Business Lines
# ============================================================

@router.post("/business-lines", response_model=BusinessLineResponse, status_code=status.HTTP_201_CREATED)
async def create_business_line_route(
    body: BusinessLineCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """创建业务线（仅超级管理员）"""
    if current_user.role != PlatformRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="仅超级管理员可操作")
    bl = await create_business_line(db, body.model_dump())
    return BusinessLineResponse(**bl.to_dict())


@router.get("/business-lines", response_model=list[BusinessLineResponse])
async def list_business_lines_route(
    db: AsyncSession = Depends(get_db),
):
    """列出业务线（无需登录）"""
    bls = await list_business_lines(db)
    return [BusinessLineResponse(**b.to_dict()) for b in bls]


# ============================================================
# License Tickets
# ============================================================

@router.post("/tickets", response_model=LicenseTicketResponse, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    body: LicenseTicketCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """创建 License 工单（销售 / 运营）"""
    if current_user.role not in [
        PlatformRole.SALES.value, PlatformRole.OPERATOR.value,
        PlatformRole.SUPER_ADMIN.value,
    ]:
        raise HTTPException(status_code=403, detail="无权创建工单")

    data = body.model_dump()
    data["applicant_id"] = str(current_user.id)
    # 销售创建的工单，自动指派给该销售
    if current_user.role == PlatformRole.SALES.value:
        data["assignee_id"] = str(current_user.id)

    ticket = await create_license_ticket(db, data)
    return LicenseTicketResponse(**ticket.to_dict())


@router.get("/tickets", response_model=list[LicenseTicketResponse])
async def list_tickets(
    status_filter: Optional[str] = None,
    tenant_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """列出 License 工单"""
    assignee_id = None
    if current_user.role == PlatformRole.SALES.value:
        # 销售只看自己名下的
        assignee_id = str(current_user.id)

    tickets = await list_license_tickets(
        db, status=status_filter, tenant_id=tenant_id,
        assignee_id=assignee_id,
    )
    return [LicenseTicketResponse(**t.to_dict()) for t in tickets]


@router.post("/tickets/{ticket_id}/approve", response_model=LicenseTicketResponse)
async def approve_ticket(
    ticket_id: str,
    body: LicenseTicketApprove = LicenseTicketApprove(),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """审批通过工单（运营）"""
    if current_user.role not in [PlatformRole.OPERATOR.value, PlatformRole.SUPER_ADMIN.value]:
        raise HTTPException(status_code=403, detail="仅运营可审批")
    try:
        ticket = await approve_license_ticket(db, ticket_id, str(current_user.id), body.remarks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")
    return LicenseTicketResponse(**ticket.to_dict())


@router.post("/tickets/{ticket_id}/reject", response_model=LicenseTicketResponse)
async def reject_ticket(
    ticket_id: str,
    body: LicenseTicketApprove = LicenseTicketApprove(),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """驳回工单（运营/超管），必须填写原因。"""
    if current_user.role not in [PlatformRole.OPERATOR.value, PlatformRole.SUPER_ADMIN.value]:
        raise HTTPException(status_code=403, detail="仅运营可驳回")
    try:
        ticket = await reject_license_ticket(db, ticket_id, str(current_user.id), body.remarks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")
    return LicenseTicketResponse(**ticket.to_dict())


@router.get("/tickets/{ticket_id}/license-key", response_model=LicenseKeyResponse)
async def get_ticket_license_key(
    ticket_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """读取已签发的 license key（运营/超管）。

    只读、可重复调用，**不会重新签名**；用于页面关闭后再次取回凭据。
    """
    if current_user.role not in [PlatformRole.OPERATOR.value, PlatformRole.SUPER_ADMIN.value]:
        raise HTTPException(status_code=403, detail="仅运营可查看 license key")
    ticket = await get_license_ticket(db, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")
    if not ticket.license_key:
        raise HTTPException(status_code=404, detail="该工单尚未签发 license key")
    return LicenseKeyResponse(
        ticket_id=str(ticket.id),
        ticket_no=ticket.ticket_no,
        tenant_id=ticket.tenant_id,
        license_key=ticket.license_key,
        expires_at=ticket.requested_expires_at.isoformat() if ticket.requested_expires_at else None,
        issued_at=ticket.license_key_issued_at.isoformat() if ticket.license_key_issued_at else None,
    )


# ============================================================
# License 续期 & 离线验签 license key（技术方案 v1.2 §0.5.2 / §0.5.4 待建项落地）
# ============================================================

@router.post("/licenses/renew", response_model=LicenseTicketResponse)
async def renew_license_route(
    body: LicenseRenewRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """License 续期（运营/超管）：以最近一张有效 license 为基线，新建 renewal 工单并延长 expires_at。"""
    if current_user.role not in [PlatformRole.OPERATOR.value, PlatformRole.SUPER_ADMIN.value]:
        raise HTTPException(status_code=403, detail="仅运营可续期")
    try:
        ticket = await renew_license(
            db,
            tenant_id=body.tenant_id,
            product=body.product,
            new_expires_at=body.new_expires_at,
            operator_id=str(current_user.id),
            remarks=body.remarks,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ticket:
        raise HTTPException(status_code=404, detail="该租户/产品无可续期的有效 license")
    return LicenseTicketResponse(**ticket.to_dict())


@router.post("/tickets/{ticket_id}/license-key", response_model=LicenseKeyResponse)
async def issue_license_key_route(
    ticket_id: str,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """签发离线验签 license key（运营/超管）：私有化实例内置 cloud 公钥本地验签+查有效期，离线可用。"""
    if current_user.role not in [PlatformRole.OPERATOR.value, PlatformRole.SUPER_ADMIN.value]:
        raise HTTPException(status_code=403, detail="仅运营可签发 license key")
    try:
        ticket = await issue_license_key(db, ticket_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")
    return LicenseKeyResponse(
        ticket_id=str(ticket.id),
        ticket_no=ticket.ticket_no,
        tenant_id=ticket.tenant_id,
        license_key=ticket.license_key,
        expires_at=ticket.requested_expires_at.isoformat() if ticket.requested_expires_at else None,
        issued_at=ticket.license_key_issued_at.isoformat() if ticket.license_key_issued_at else None,
    )


@router.post("/licenses/verify", response_model=LicenseKeyVerifyResponse)
async def verify_license_key_route(body: LicenseKeyVerifyRequest):
    """验签 license key 自检（无需登录：验签只依赖公钥，供私有化实例调试/对接自测）。"""
    from app.main import jwt_service
    try:
        claims = jwt_service.verify_license_key(body.license_key)
        return LicenseKeyVerifyResponse(valid=True, claims=claims)
    except ValueError as e:
        return LicenseKeyVerifyResponse(valid=False, error=str(e))


@router.post("/licenses/issue-free")
async def issue_free_license_route(
    body: LicenseIssueFreeRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """为指定租户账号签发/返回免费 license（平台身份，幂等）。

    幂等键 = 该 email 对应的 users.id（user_licenses.user_id 唯一）。
    注册流程内部也调用同一 service，本端点供联调/补发。
    """
    user = (
        await db.execute(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    ).scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "租户账号不存在"})
    row = await issue_free_license(db, user)
    return {"data": row.to_dict()}


@router.get("/licenses/current", response_model=LicenseCurrentResponse)
async def current_license_route(
    db: AsyncSession = Depends(get_db),
    token: str = Depends(require_token),
):
    """客户端登录后拉取当前 license（tier/额度/到期/revoked）。

    微会计个人账号可无 tenant_id，故用 JWT 的 sub（users.id）定位，不依赖 tenant_id。
    """
    from app.main import jwt_service
    try:
        payload = jwt_service.verify_token(token)
    except ValueError as e:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": str(e)})
    if payload.get("account_type") != "tenant":
        raise HTTPException(status_code=403, detail={"code": "NOT_TENANT_ACCOUNT", "message": "非租户账号"})
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": "Token 缺少 sub"})
    user = (await db.execute(select(User).where(User.id == uuid.UUID(sub)))).scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "账号不存在"})
    row = await get_current_license(db, user.id)
    if not row:
        raise HTTPException(status_code=404, detail={"code": "LICENSE_NOT_FOUND", "message": "尚无 license"})
    return LicenseCurrentResponse(
        license_id=str(row.id), tier=row.tier,
        max_account_sets=row.max_account_sets,
        ai_free_quota_monthly=row.ai_free_quota_monthly,
        modules_version=row.modules_version,
        expires_at=row.expires_at.isoformat(),
        revoked=row.revoked, license_key=row.license_key,
    )


@router.post("/licenses/upgrade")
async def upgrade_license_route(
    body: LicenseUpgradeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """订阅支付成功回调：校验 HMAC-SHA256 签名后同 license_id 升级。

    header X-Payment-Signature = HMAC_SHA256(raw_body, CLOUD_PAYMENT_WEBHOOK_SECRET)
    """
    secret = settings.payment_webhook_secret
    if not secret:
        raise HTTPException(status_code=500, detail={"code": "PAYMENT_SECRET_NOT_CONFIGURED", "message": "支付回调密钥未配置"})
    import hashlib, hmac
    raw = await request.body()
    sig = request.headers.get("X-Payment-Signature", "")
    expect = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expect):
        raise HTTPException(status_code=401, detail={"code": "PAYMENT_SIGNATURE_INVALID", "message": "支付回调签名无效"})
    try:
        row = await upgrade_license(
            db, license_id=uuid.UUID(body.license_id), tier=body.tier,
            ai_quota=body.ai_free_quota_monthly, expires_at=body.expires_at,
        )
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "LICENSE_ID_INVALID", "message": "license_id 格式错误"})
    if not row:
        raise HTTPException(status_code=404, detail={"code": "LICENSE_NOT_FOUND", "message": "license 不存在"})
    return {"data": row.to_dict()}


@router.post("/licenses/activate", response_model=LicenseActivateResponse)
async def activate_license_route(
    body: LicenseActivateRequest,
    db: AsyncSession = Depends(get_db),
):
    """在线激活/状态校验（微会计单机版）：license_key 自证，无需平台 token。

    错误码: LICENSE_INVALID_SIGNATURE / LICENSE_EXPIRED / LICENSE_REVOKED /
            LICENSE_NOT_FOUND / LICENSE_PRODUCT_MISMATCH
    """
    try:
        data = await activate_license(db, license_key=body.license_key, product=body.product)
        return LicenseActivateResponse(**data)
    except ValueError as e:
        code = str(e)
        if code in (
            "LICENSE_INVALID_SIGNATURE", "LICENSE_EXPIRED", "LICENSE_REVOKED",
            "LICENSE_NOT_FOUND", "LICENSE_PRODUCT_MISMATCH",
        ):
            raise HTTPException(status_code=401, detail={"code": code, "message": code})
        raise HTTPException(status_code=400, detail={"code": "LICENSE_ERROR", "message": code})



@router.get("/tenant/me")
async def tenant_me(tenant: TenantContext = Depends(get_current_tenant_user)):
    """租户自助中心：当前租户基本信息。"""
    return {
        "tenant_id": tenant.tenant_id,
        "email": tenant.email,
        "products": tenant.products,
        "roles": tenant.roles,
    }


@router.get("/tenant/tickets", response_model=list[LicenseTicketResponse])
async def list_tenant_tickets(
    db: AsyncSession = Depends(get_db),
    tenant: TenantContext = Depends(get_current_tenant_user),
):
    """租户自助中心：列出本租户自己的 License 工单。"""
    tickets = await list_license_tickets(db, tenant_id=tenant.tenant_id)
    return [LicenseTicketResponse(**t.to_dict()) for t in tickets]


# ============================================================
# 登录审计（B1b，平台运维/超管只读）
# ============================================================

@router.get("/login-audits")
async def list_login_audits_route(
    email: Optional[str] = None,
    application: Optional[str] = None,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """登录审计查询：按邮箱/命名空间过滤，返回最近 N 条（含 IP/UA/结果）。"""
    if current_user.role not in (
        PlatformRole.SUPER_ADMIN.value,
        PlatformRole.OPERATOR.value,
        PlatformRole.DEVOPS.value,
    ):
        raise HTTPException(status_code=403, detail="无权查看登录审计")
    rows = await list_login_audits(db, email=email, application=application, limit=limit)
    return {"data": [r.to_dict() for r in rows]}


# ============================================================
# 邮件设置（B2，仅 super_admin；授权码永不回明文）
# ============================================================

def _require_super_admin(current_user) -> None:
    if current_user.role != PlatformRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="仅超级管理员可访问邮件设置")


@router.get("/settings/mail", response_model=MailSettingsResponse)
async def get_mail_settings_route(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    _require_super_admin(current_user)
    row = await get_mail_settings(db)
    if not row:
        return MailSettingsResponse(
            smtp_host="", smtp_port=465, smtp_user="", password_masked="",
            from_address="", configured=False, updated_at=None,
        )
    return MailSettingsResponse(**row.to_dict())


@router.put("/settings/mail", response_model=MailSettingsResponse)
async def put_mail_settings_route(
    body: MailSettingsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    _require_super_admin(current_user)
    try:
        row = await save_mail_settings(
            db, host=body.smtp_host, port=body.smtp_port, user=body.smtp_user,
            secret=body.password, from_address=body.from_address,
            updated_by=current_user.id,
        )
    except MailConfigError as e:
        raise HTTPException(status_code=500, detail={"code": "MAIL_CONFIG_ERROR", "message": str(e)}) from e
    return MailSettingsResponse(**row.to_dict())


@router.post("/settings/mail/test")
async def test_mail_settings_route(
    body: MailTestRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """测试发信：用当前表单值（若提供）或已存配置，不保存配置。"""
    _require_super_admin(current_user)
    override = None
    if body.password is not None or body.smtp_host is not None:
        override = {
            "smtp_host": body.smtp_host, "smtp_port": body.smtp_port,
            "smtp_user": body.smtp_user, "password": body.password,
            "from_address": body.from_address,
        }
    try:
        await send_mail(
            db, to=body.to, subject="知微云邮件设置测试",
            body="这是一封测试邮件，如收到说明 SMTP 配置正确。",
            override=override,
        )
    except MailConfigError as e:
        raise HTTPException(status_code=500, detail={"code": "MAIL_CONFIG_ERROR", "message": str(e)}) from e
    return {"ok": True}


# ============================================================
# Finance / Ops (P1)
# ============================================================

@router.post("/tickets/{ticket_id}/finance-confirm", response_model=LicenseTicketResponse)
async def finance_confirm_ticket_route(
    ticket_id: str,
    body: LicenseTicketApprove,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """财务确认收款（财务/运营/超管）：工单 pending→paid，记录确认人。"""
    if current_user.role not in [
        PlatformRole.FINANCE.value,
        PlatformRole.OPERATOR.value,
        PlatformRole.SUPER_ADMIN.value,
    ]:
        raise HTTPException(status_code=403, detail="仅财务可确认收款")
    try:
        ticket = await finance_confirm_ticket(db, ticket_id, str(current_user.id), body.remarks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ticket:
        raise HTTPException(status_code=404, detail="工单不存在")
    return LicenseTicketResponse(**ticket.to_dict())


@router.get("/instances")
async def list_instances_route(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """运维：私有化实例清单（凭证视角，含验签自检）。"""
    if current_user.role not in [
        PlatformRole.DEVOPS.value,
        PlatformRole.OPERATOR.value,
        PlatformRole.SUPER_ADMIN.value,
    ]:
        raise HTTPException(status_code=403, detail="无权查看")
    data = await list_private_instances(db)
    return {"data": data}


# ============================================================
# Heartbeat（私有化实例在线心跳，通用，license key 自证）
# ============================================================

class HeartbeatRequest(BaseModel):
    license_key: str = Field(..., description="实例持有的 cloud 签发 license key，用于自证身份")
    instance_domain: str = Field(..., description="实例访问域名，如 dna.ecms.ziwi.cn")
    version: Optional[str] = Field(default=None, description="实例版本号（可选）")


@router.post("/heartbeat")
async def heartbeat_route(
    body: HeartbeatRequest,
    db: AsyncSession = Depends(get_db),
):
    """私有化实例心跳上报。

    通用：任何持 cloud 签发 license key 的私有化实例均可调用，无需平台账号 token。
    cloud 用 RS256 公钥验签确认 tenant 身份后 upsert 心跳记录。
    """
    try:
        result = await record_heartbeat(
            db,
            license_key=body.license_key,
            instance_domain=body.instance_domain,
            version=body.version,
        )
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    return {"ok": True, "data": result}


@router.get("/instances/heartbeats")
async def list_heartbeats_route(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_platform_user),
):
    """运维：查看所有实例最近心跳（含在线/离线）。"""
    if current_user.role not in [
        PlatformRole.DEVOPS.value,
        PlatformRole.OPERATOR.value,
        PlatformRole.SUPER_ADMIN.value,
    ]:
        raise HTTPException(status_code=403, detail="无权查看")
    hb = await get_heartbeat_map(db)
    out = []
    now = datetime.now(timezone.utc)
    for tid, domains in hb.items():
        for dom, seen in domains.items():
            delta = (now - seen).total_seconds()
            out.append({
                "tenant_id": tid,
                "instance_domain": dom,
                "last_seen_at": seen.isoformat(),
                "online": delta <= 600,
            })
    return {"data": out}
