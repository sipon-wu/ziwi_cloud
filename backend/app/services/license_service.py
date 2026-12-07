"""用户 license 发放/升级服务（§1.6）。

- 免费档：tier=free / 10 账套 / 10 次 AI 月 / modules 全开 / 2036-12-31 / revoked=false；
- 幂等：同一 user 重复 issue_free 返回既有 license；
- 升级：同一 license_id 改 tier/AI 额度/到期，重签 license_key。
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.platform import UserLicense
from app.models.user import User
from app.services.platform_service import LICENSE_MODULES

FREE_EXPIRES_AT = datetime(2036, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
FREE_TIER = "free"


def _claims_for(license_row: UserLicense, user: User) -> dict:
    return {
        "license_id": str(license_row.id),
        "ticket_no": f"FREE-{str(license_row.id)[:8].upper()}",
        "tenant_id": license_row.tenant_id,
        "tenant_name": user.display_name,
        "products": ["finance"],
        "application": "finance",
        "tier": license_row.tier,
        "seats": 1,
        "max_account_sets": license_row.max_account_sets,
        "ai_free_quota_monthly": license_row.ai_free_quota_monthly,
        "deploy_mode": "saas",
        "modules": list(LICENSE_MODULES),
        "modules_version": license_row.modules_version,
    }


async def _sign(db: AsyncSession, row: UserLicense, user: User) -> None:
    from app.main import jwt_service
    row.license_key = jwt_service.create_license_key(_claims_for(row, user), expires_at=row.expires_at)
    row.issued_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(row)


async def issue_free_license(db: AsyncSession, user: User) -> UserLicense:
    """注册成功（邮箱验证通过）后调用；同一用户幂等返回既有 license。"""
    existing = (
        await db.execute(select(UserLicense).where(UserLicense.user_id == user.id))
    ).scalars().first()
    if existing:
        return existing
    row = UserLicense(
        user_id=user.id,
        tenant_id=user.tenant_id,
        tier=FREE_TIER,
        max_account_sets=10,
        ai_free_quota_monthly=10,
        modules_version=1,
        expires_at=FREE_EXPIRES_AT,
        revoked=False,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    await _sign(db, row, user)
    return row


async def get_current_license(db: AsyncSession, user_id) -> Optional[UserLicense]:
    return (
        await db.execute(select(UserLicense).where(UserLicense.user_id == user_id))
    ).scalars().first()


async def upgrade_license(
    db: AsyncSession, *, license_id, tier: str, ai_quota: int, expires_at: datetime
) -> Optional[UserLicense]:
    """同一 license_id 升级；不存在返回 None。签名校验由端点层负责。"""
    row = (await db.execute(select(UserLicense).where(UserLicense.id == license_id))).scalars().first()
    if not row:
        return None
    row.tier = tier
    row.ai_free_quota_monthly = int(ai_quota)
    row.expires_at = expires_at
    row.modules_version += 1
    await db.commit()
    user = (await db.execute(select(User).where(User.id == row.user_id))).scalars().first()
    if not user:
        raise RuntimeError("license owner not found")
    await _sign(db, row, user)
    return row
