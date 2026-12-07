import uuid
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.models.platform import PlatformUser
from app.schemas.user import UserRegisterRequest, UserResponse
from app.core.security import hash_password, verify_password


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def register(self, req: UserRegisterRequest) -> UserResponse:
        app = (getattr(req, "application", None) or "default")
        email_norm = req.email.strip().lower()
        existing = await self.db.execute(
            select(User).where(func.lower(User.email) == email_norm, User.application == app)
        )
        if existing.scalar_one_or_none():
            raise ValueError("Email already registered")
        # 仅 default 命名空间保留"禁止用平台账号邮箱注册"的旧约束；
        # school/mfg/finance 各自独立命名空间，允许同邮箱跨产品线。
        if app == "default":
            platform_owner = await self.db.execute(
                select(PlatformUser).where(func.lower(PlatformUser.email) == email_norm)
            )
            if platform_owner.scalar_one_or_none():
                raise ValueError("Email already registered")

        user = User(
            id=uuid.uuid4(),
            email=email_norm,
            application=app,
            password_hash=hash_password(req.password),
            display_name=req.display_name,
            phone=req.phone,
            org=req.org,
            tenant_id=req.tenant_id,
        )
        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return UserResponse.model_validate(user)

    async def authenticate(self, email: str, password: str, application: str = "default") -> User:
        result = await self.db.execute(
            select(User).where(
                func.lower(User.email) == email.strip().lower(),
                User.application == application,
            )
        )
        user = result.scalar_one_or_none()
        if not user or not verify_password(password, user.password_hash):
            raise ValueError("Invalid email or password")
        if not user.is_active:
            raise ValueError("Account is disabled")

        # ── 租户 license 门禁：cloud 签发的有效 license 才能登录 ──
        # 仅作用于带 tenant_id 的租户账号；平台/测试账号(tenant_id=None)不受影响。
        if user.tenant_id:
            from app.services.platform_service import list_license_tickets
            from datetime import datetime, timezone

            now = datetime.now(timezone.utc)
            tks = await list_license_tickets(self.db, tenant_id=user.tenant_id)
            valid = [
                t for t in tks
                if t.status in ("approved", "completed")
                and t.requested_expires_at
                and t.requested_expires_at > now
            ]
            if not valid:
                raise ValueError("租户许可证无效或已过期，请联系运营签发")

        return user

    async def get_user_by_id(self, user_id: uuid.UUID) -> Optional[User]:
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()
