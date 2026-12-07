"""Authentication endpoints – login, register, refresh, me."""

import uuid
from typing import Optional
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import update, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.jwt_service import JWTService
from app.core.security import verify_password, hash_password
from app.services.auth_service import AuthService
from app.services.platform_service import (
    authenticate_platform_user, get_platform_user, get_platform_user_by_email,
)
from app.services.license_service import issue_free_license
from app.services.audit_service import record_login
from app.services.login_limit_service import (
    MAX_FAILS, clear_failures, lock_state, record_failure,
)
from app.schemas.user import UserRegisterRequest, UserResponse
from app.schemas.auth import LoginRequest, TokenResponse, RefreshRequest
from app.schemas import (
    ChangePasswordRequest, VerificationCodeSend, VerificationCodeVerify,
    PasswordResetByCode,
)
from app.services.verification_service import (
    send_code, verify_code, decode_reset_token,
)
from app.services.platform_service import reset_password_by_email
from app.config import settings
from app.services.user_service import UserService
from app.models.token import RefreshTokenRecord
from app.api.deps import require_token

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _get_jwt_service() -> JWTService:
    from app.main import get_jwt_service
    return get_jwt_service()


@router.post("/register", status_code=201)
async def register(req: UserRegisterRequest, db: AsyncSession = Depends(get_db)):
    service = AuthService(db)
    try:
        user = await service.register(req)
        # §1.6：注册成功（邮箱验证码已校验由客户端流程保证）即自动签发免费 license，用户无感
        row = await issue_free_license(db, await UserService(db).get_by_id(user.id))
        return {
            "data": {**user.model_dump(mode="json"), "license": row.to_dict()},
        }
    except ValueError as e:
        msg = str(e)
        if "already registered" in msg:
            raise HTTPException(status_code=409, detail={"code": "EMAIL_EXISTS", "message": msg})
        raise HTTPException(status_code=400, detail={"code": "REGISTER_FAILED", "message": msg})


@router.post("/login")
async def login(req: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    service = AuthService(db)
    locked, remain = await lock_state(
        db, application=req.application, email=req.email
    )
    if locked:
        raise HTTPException(
            status_code=423,
            detail={"code": "ACCOUNT_LOCKED", "message": f"失败次数过多，请 {remain} 秒后再试"},
        )
    try:
        user = await service.authenticate(req.email, req.password, req.application)
    except ValueError as e:
        cnt = await record_failure(db, application=req.application, email=req.email)
        await record_login(
            db, email=req.email, application=req.application, account_type="tenant",
            result="fail", fail_reason=str(e)[:64], request=request,
        )
        if cnt >= MAX_FAILS:
            raise HTTPException(
                status_code=423,
                detail={"code": "ACCOUNT_LOCKED", "message": f"失败次数过多，请 {MAX_FAILS} 次后锁定 15 分钟"},
            )
        raise HTTPException(status_code=401, detail={"code": "AUTH_FAILED", "message": str(e)})

    jwt_svc = _get_jwt_service()
    tenant_roles = ["tenant_admin"] if user.is_superuser else []
    access_token = jwt_svc.create_access_token(
        sub=str(user.id), email=user.email, tenant_id=user.tenant_id, products=user.products,
        account_type="tenant", roles=tenant_roles, env=settings.env,
        extra_claims={"aud": req.application, "application": req.application},
    )

    # ── refresh token rotation: create tracking record ──
    family_id = str(uuid.uuid4())
    jti = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    record = RefreshTokenRecord(
        jti=jti,
        user_id=user.id,
        family_id=family_id,
        status="active",
        issued_at=now,
        expires_at=now + timedelta(days=settings.jwt_refresh_expire_days),
    )
    db.add(record)
    await db.commit()

    refresh_token = jwt_svc.create_refresh_token(
        sub=str(user.id), jti=jti, family_id=family_id, application=req.application,
    )
    await clear_failures(db, application=req.application, email=req.email)
    await record_login(
        db, email=req.email, application=req.application, account_type="tenant",
        result="success", user_id=user.id, request=request, session_id=jti,
    )

    return {
        "data": TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=settings.jwt_access_expire_minutes * 60,
        ).model_dump()
    }


@router.post("/refresh")
async def refresh(req: RefreshRequest, db: AsyncSession = Depends(get_db)):
    """Refresh token rotation with replay detection (RFC 9700).

    Normal flow:
        1. Verify the inbound refresh_token.
        2. Atomically mark its ``jti`` as ``used``.
        3. Issue a new refresh_token (same family, new jti) and access_token.

    Replay detection:
        If a token already marked ``used`` is presented again, the **entire
        family** is revoked — forcing the legitimate holder to re-authenticate.
    """
    jwt_svc = _get_jwt_service()

    # ── 1. verify signature & expiry ──
    try:
        payload = jwt_svc.verify_token(req.refresh_token)
    except ValueError as e:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": str(e)})

    # ── 2. validate token type ──
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": "Not a refresh token"})

    jti: Optional[str] = payload.get("jti")
    family_id: Optional[str] = payload.get("family_id")
    sub: Optional[str] = payload.get("sub")
    app: str = payload.get("application") or "default"

    if not jti or not family_id or not sub:
        raise HTTPException(status_code=401, detail={
            "code": "INVALID_TOKEN", "message": "Token missing jti, family_id, or sub",
        })

    # ── 3. atomic status transition: active → used ──
    result = await db.execute(
        update(RefreshTokenRecord)
        .where(RefreshTokenRecord.jti == jti, RefreshTokenRecord.status == "active")
        .values(status="used")
        .returning(RefreshTokenRecord.id)
    )
    updated_id = result.scalar_one_or_none()

    if updated_id is None:
        # Another request already consumed this token — check current status.
        record_result = await db.execute(
            select(RefreshTokenRecord).where(RefreshTokenRecord.jti == jti)
        )
        record: Optional[RefreshTokenRecord] = record_result.scalar_one_or_none()

        if record is None or record.status == "revoked":
            raise HTTPException(status_code=401, detail={
                "code": "INVALID_TOKEN", "message": "Token not found or revoked",
            })

        if record.status == "used":
            # ⚠️  replay attack detected — revoke the entire family ⚠️
            await db.execute(
                update(RefreshTokenRecord)
                .where(RefreshTokenRecord.family_id == record.family_id)
                .values(status="revoked")
            )
            await db.commit()
            raise HTTPException(status_code=401, detail={
                "code": "TOKEN_REUSE_DETECTED",
                "message": "Token reuse detected — entire token family revoked",
            })

        # Should never reach here (only valid statuses are active/used/revoked).
        raise HTTPException(status_code=401, detail={
            "code": "INVALID_TOKEN", "message": "Unexpected token status",
        })

    # ── 4. normal rotation: issue new tokens ──
    new_jti = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    new_record = RefreshTokenRecord(
        jti=new_jti,
        user_id=uuid.UUID(sub),
        family_id=family_id,
        status="active",
        issued_at=now,
        expires_at=now + timedelta(days=settings.jwt_refresh_expire_days),
    )
    db.add(new_record)
    await db.commit()

    # ── 5. look up user for full access_token claims ──
    user_service = UserService(db)
    user = await user_service.get_by_id(uuid.UUID(sub))
    if not user:
        raise HTTPException(status_code=404, detail={
            "code": "USER_NOT_FOUND", "message": "User not found",
        })

    # ── 6. issue new token pair ──
    tenant_roles = ["tenant_admin"] if user.is_superuser else []
    new_access_token = jwt_svc.create_access_token(
        sub=str(user.id),
        email=user.email,
        tenant_id=user.tenant_id,
        products=user.products,
        account_type="tenant",
        roles=tenant_roles,
        env=settings.env,
        extra_claims={"aud": app, "application": app},
    )
    new_refresh_token = jwt_svc.create_refresh_token(
        sub=str(user.id), jti=new_jti, family_id=family_id, application=app,
    )

    return {
        "data": TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            expires_in=settings.jwt_access_expire_minutes * 60,
        ).model_dump()
    }


@router.post("/unified-login")
async def unified_login(req: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """统一登录：自动识别平台 / 租户账号，返回对应 JWT（含 account_type / roles）。"""
    jwt_svc = _get_jwt_service()
    locked, remain = await lock_state(db, application=req.application, email=req.email)
    if locked:
        raise HTTPException(
            status_code=423,
            detail={"code": "ACCOUNT_LOCKED", "message": f"失败次数过多，请 {remain} 秒后再试"},
        )

    # 1) 先试平台账号（运营 / 销售 / 运维 / 财务 / 实施）
    platform_user = await authenticate_platform_user(db, req.email, req.password)
    if platform_user:
        access_token = jwt_svc.create_access_token(
            sub=str(platform_user.id),
            email=platform_user.email,
            tenant_id=None,
            products=[f"platform:{platform_user.role}"],
            account_type="platform",
            roles=[platform_user.role],
            env=settings.env,
            extra_claims={"token_version": platform_user.token_version or 0},
        )
        await clear_failures(db, application=req.application, email=req.email)
        await record_login(
            db, email=req.email, application="default", account_type="platform",
            result="success", user_id=platform_user.id, request=request,
        )
        return {
            "data": TokenResponse(
                access_token=access_token,
                refresh_token="",
                expires_in=settings.jwt_access_expire_minutes * 60,
            ).model_dump(),
            "account_type": "platform",
        }

    # 1.5) 防跨表同邮箱碰撞：若平台已存在该邮箱账号，绝不再落到租户表匹配
    #      （否则同邮箱的租户孤儿账号会被误登，发出 tenant_id 为空的坏 token）
    platform_email_owner = await get_platform_user_by_email(db, req.email)
    if platform_email_owner:
        await record_failure(db, application=req.application, email=req.email)
        raise HTTPException(
            status_code=401,
            detail={"code": "AUTH_FAILED", "message": "邮箱或密码错误"},
        )

    # 2) 再试租户账号（tenant owner / 财务等管理角色）
    try:
        user = await AuthService(db).authenticate(req.email, req.password, req.application)
    except ValueError:
        cnt = await record_failure(db, application=req.application, email=req.email)
        await record_login(
            db, email=req.email, application=req.application, account_type="tenant",
            result="fail", fail_reason="AUTH_FAILED", request=request,
        )
        if cnt >= MAX_FAILS:
            raise HTTPException(
                status_code=423,
                detail={"code": "ACCOUNT_LOCKED", "message": "失败次数过多，请 15 分钟后再试"},
            )
        raise HTTPException(
            status_code=401,
            detail={"code": "AUTH_FAILED", "message": "邮箱或密码错误"},
        )
    tenant_roles = ["tenant_admin"] if user.is_superuser else []
    access_token = jwt_svc.create_access_token(
        sub=str(user.id),
        email=user.email,
        tenant_id=user.tenant_id,
        products=user.products,
        account_type="tenant",
        roles=tenant_roles,
        env=settings.env,
        extra_claims={"aud": req.application, "application": req.application},
    )
    await clear_failures(db, application=req.application, email=req.email)
    await record_login(
        db, email=req.email, application=req.application, account_type="tenant",
        result="success", user_id=user.id, request=request,
    )
    return {
        "data": TokenResponse(
            access_token=access_token,
            refresh_token="",
            expires_in=settings.jwt_access_expire_minutes * 60,
        ).model_dump(),
        "account_type": "tenant",
    }


@router.post("/dev-token")
async def dev_token():
    """长效测试 token —— 仅供预发布/测试环境一次性取用并写死到配置，跑通真实 cloud 验签链路。

    安全约束：
      - 仅当 CLOUD_DEV_TOKEN_ENABLED=true 时返回，生产默认 403（不暴露）；
      - 返回固定低权限测试身份(tester)，非真实账号、无管理权限；
      - token 标注 test=true / env=staging，供业务后端明确识别为测试授权。
    """
    if not settings.dev_token_enabled:
        raise HTTPException(
            status_code=403,
            detail={"code": "DEV_TOKEN_DISABLED", "message": "dev-token endpoint disabled in production"},
        )
    jwt_svc = _get_jwt_service()
    expire_min = 60 * 24 * 365  # 365 天长效
    token = jwt_svc.create_access_token(
        sub="dev-test",
        email="dev@ziwi.cn",
        tenant_id=None,
        products=["platform:tester"],
        account_type="platform",
        roles=["tester"],
        env="staging",
        expires_minutes=expire_min,
        extra_claims={"test": True},
    )
    return {
        "data": {
            "access_token": token,
            "expires_in": expire_min * 60,
            "note": "长效测试 token，仅用于预发布环境写死授权；env=staging, test=true，非真实账号权限，请勿用于生产。",
        }
    }


@router.get("/me")
async def me(db: AsyncSession = Depends(get_db), token: str = Depends(require_token)):
    jwt_svc = _get_jwt_service()
    try:
        payload = jwt_svc.verify_token(token)
    except ValueError as e:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": str(e)})

    service = UserService(db)
    user = await service.get_by_email(payload.get("email", ""), payload.get("aud") or "default")
    if not user:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "User not found"})
    return {"data": UserResponse.model_validate(user).model_dump(mode="json")}


@router.post("/change-password")
async def change_password(
    req: ChangePasswordRequest,
    db: AsyncSession = Depends(get_db),
    token: str = Depends(require_token),
):
    """自助改密（平台 / 租户通用）：校验旧密 → 重设 → 使该用户所有 refresh token 失效。"""
    jwt_svc = _get_jwt_service()
    try:
        payload = jwt_svc.verify_token(token)
    except ValueError as e:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": str(e)})

    sub = payload.get("sub")
    account_type = payload.get("account_type")
    if not sub:
        raise HTTPException(status_code=401, detail={"code": "INVALID_TOKEN", "message": "Token missing sub"})

    # 1) 按身份取用户
    if account_type == "platform":
        user = await get_platform_user(db, sub)
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail={"code": "USER_NOT_FOUND", "message": "账号不存在或已被禁用"})
    else:
        user = await UserService(db).get_by_id(uuid.UUID(sub))
        if not user:
            raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "User not found"})

    # 2) 校验旧密
    if not verify_password(req.old_password, user.password_hash):
        raise HTTPException(
            status_code=422,
            detail={"code": "OLD_PASSWORD_WRONG", "message": "原密码错误"},
        )

    # 3) 重设新密 + 平台账号 token_version +1（立即踢掉旧 access token）
    user.password_hash = hash_password(req.new_password)
    if account_type == "platform":
        user.token_version = (user.token_version or 0) + 1
    await db.commit()

    # 4) 使该用户所有 refresh token 失效（强制重新登录）
    await db.execute(
        update(RefreshTokenRecord)
        .where(RefreshTokenRecord.user_id == uuid.UUID(sub))
        .values(status="revoked")
    )
    await db.commit()

    return {"data": {"ok": True, "message": "密码已修改，请重新登录"}}


# ============================================================
# 邮箱验证码 + 找回密码（B2：通道无关，邮件先行，短信预留）
# ============================================================

@router.post("/verification-code/send")
async def verification_code_send(
    body: VerificationCodeSend,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """发送验证码（公开端点，靠限频防刷；账号不存在也返回 ok 防枚举）。"""
    ip = request.client.host if request.client else None
    cooldown = await send_code(
        db, account=body.account, channel=body.channel,
        purpose=body.purpose, request_ip=ip,
    )
    return {"ok": True, "cooldown_seconds": cooldown}


@router.post("/verification-code/verify")
async def verification_code_verify(
    body: VerificationCodeVerify,
    db: AsyncSession = Depends(get_db),
):
    """校验验证码，成功返回一次性 reset_token（5 分钟）。"""
    token = await verify_code(
        db, account=body.account, code=body.code, purpose=body.purpose,
    )
    return {"ok": True, "reset_token": token}


@router.post("/password/reset")
async def password_reset_by_code(
    body: PasswordResetByCode,
    db: AsyncSession = Depends(get_db),
):
    """凭 reset_token 重置密码；重置后撤销该用户全部 refresh token。"""
    if not decode_reset_token(
        body.reset_token, account=body.account, purpose="reset"
    ):
        raise HTTPException(
            status_code=401,
            detail={"code": "RESET_TOKEN_INVALID", "message": "重置令牌无效或已过期"},
        )
    try:
        result = await reset_password_by_email(db, body.account, body.new_password)
    except ValueError as e:
        if str(e).startswith("AMBIGUOUS_EMAIL"):
            raise HTTPException(
                status_code=409,
                detail={"code": "AMBIGUOUS_EMAIL", "message": "该邮箱存在多个产品线账号，请从对应产品入口重置"},
            )
        raise
    if not result:
        # 防枚举：账号不存在也返回 ok（与契约 R10 一致）
        return {"ok": True}
    # 撤销该用户全部 refresh token（仅 users 表账号；平台账号另由 token_version 处理）
    if result["account_type"] == "tenant":
        await db.execute(
            update(RefreshTokenRecord)
            .where(RefreshTokenRecord.user_id == uuid.UUID(result["id"]))
            .values(status="revoked")
        )
    # 平台账号的 token_version 已由 reset_password_by_email 内部 +1，勿重复递增
    await db.commit()
    return {"ok": True}
