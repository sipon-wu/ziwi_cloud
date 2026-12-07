"""登录审计服务（B1b）：记录与查询。

IP 来源：nginx 已注入 X-Real-IP / X-Forwarded-For，优先取 XFF 第一段，
其次 X-Real-IP，最后 request.client.host（直连/容器内）。
"""
from datetime import datetime, timezone
from typing import Optional
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.platform import LoginAudit


def client_ip(request: Request) -> Optional[str]:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()
    return request.client.host if request.client else None


async def record_login(
    db: AsyncSession,
    *,
    email: str,
    application: str = "default",
    account_type: str = "tenant",
    result: str,
    user_id=None,
    fail_reason: Optional[str] = None,
    request: Optional[Request] = None,
    session_id: Optional[str] = None,
) -> None:
    row = LoginAudit(
        user_id=user_id,
        application=application,
        email=email.strip().lower(),
        account_type=account_type,
        result=result,
        fail_reason=fail_reason,
        ip=client_ip(request) if request is not None else None,
        user_agent=(request.headers.get("user-agent") or "")[:255] if request is not None else None,
        session_id=session_id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.commit()


async def list_login_audits(
    db: AsyncSession,
    *,
    email: Optional[str] = None,
    application: Optional[str] = None,
    limit: int = 50,
) -> list[LoginAudit]:
    q = select(LoginAudit)
    if email:
        q = q.where(LoginAudit.email == email.strip().lower())
    if application:
        q = q.where(LoginAudit.application == application)
    q = q.order_by(LoginAudit.created_at.desc()).limit(max(1, min(limit, 500)))
    return list((await db.execute(q)).scalars().all())
