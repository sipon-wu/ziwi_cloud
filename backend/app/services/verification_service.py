"""验证码服务：生成/校验/限频，通道无关；发送走 ChannelSender 适配器。

- 只存 code_hash（sha256+salt 后 hex），明文只在内存与邮件正文；
- 10 分钟有效、最多 5 次尝试、校验成功即 used（一次性）；
- 限频：同账号 60s/1 条、同账号 5 条/小时、同 IP 20 条/小时（应用层查最近记录计数）；
- 短信通道本期仅留接口，返回 CHANNEL_NOT_ENABLED。
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Protocol

from fastapi import HTTPException
from jose import jwt
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.platform import VerificationCode
from app.models.user import User
from app.services.mail_service import MailConfigError, send_mail

logger = logging.getLogger(__name__)

CODE_TTL_MINUTES = 10
MAX_ATTEMPTS = 5
RESET_TOKEN_MINUTES = 5
COOLDOWN_SECONDS = 60
PER_ACCOUNT_HOUR = 5
PER_IP_HOUR = 20


class ChannelSender(Protocol):
    async def send(self, account: str, code: str, purpose: str) -> None: ...


class EmailSender:
    def __init__(self, db: AsyncSession): self.db = db
    async def send(self, account: str, code: str, purpose: str) -> None:
        label = {"register": "注册", "reset": "找回密码", "login": "登录"}.get(purpose, purpose)
        body = f"【知微云】您的{label}验证码为 {code}，10 分钟内有效，请勿泄露。"
        await send_mail(self.db, to=account, subject=f"知微云{label}验证码", body=body)


class SmsSender:
    async def send(self, account: str, code: str, purpose: str) -> None:
        raise HTTPException(status_code=501, detail={"code": "CHANNEL_NOT_ENABLED", "message": "短信通道暂未开通"})


def sender_for(channel: str, db: AsyncSession) -> ChannelSender:
    if channel == "email":
        return EmailSender(db)
    return SmsSender()


def _hash_code(code: str, account: str, purpose: str) -> str:
    salt = f"{account.lower()}|{purpose}".encode("utf-8")
    return hashlib.sha256(salt + code.encode("utf-8")).hexdigest()


async def _count_recent(db: AsyncSession, *, account: Optional[str], ip: Optional[str], since: datetime) -> int:
    q = select(func.count(VerificationCode.id)).where(VerificationCode.created_at >= since)
    if account:
        q = q.where(VerificationCode.account == account)
    if ip:
        q = q.where(VerificationCode.request_ip == ip)
    return int((await db.execute(q)).scalar() or 0)


async def send_code(db: AsyncSession, *, account: str, channel: str, purpose: str, request_ip: Optional[str]) -> int:
    """发送验证码，返回冷却秒数；超限抛 429。"""
    acct = account.strip().lower()
    if channel == "sms":
        raise HTTPException(status_code=501, detail={"code": "CHANNEL_NOT_ENABLED", "message": "短信通道暂未开通"})
    now = datetime.now(timezone.utc)
    # 防枚举：reset/login 时账号不存在也返回 200，但不发信（避免成为任意邮箱发信机）
    if purpose in ("reset", "login"):
        exists = (
            await db.execute(select(User.id).where(func.lower(User.email) == acct))
        ).scalars().first()
        if not exists:
            return COOLDOWN_SECONDS
    since_cooldown = now - timedelta(seconds=COOLDOWN_SECONDS)
    recent1 = await _count_recent(db, account=acct, ip=None, since=since_cooldown)
    if recent1:
        raise HTTPException(status_code=429, detail={"code": "RATE_LIMITED", "message": f"请 {COOLDOWN_SECONDS} 秒后再试"})
    since_hour = now - timedelta(hours=1)
    if await _count_recent(db, account=acct, ip=None, since=since_hour) >= PER_ACCOUNT_HOUR:
        raise HTTPException(status_code=429, detail={"code": "RATE_LIMITED", "message": "该邮箱本小时验证码已超限"})
    if request_ip and await _count_recent(db, account=None, ip=request_ip, since=since_hour) >= PER_IP_HOUR:
        raise HTTPException(status_code=429, detail={"code": "RATE_LIMITED", "message": "该 IP 本小时验证码已超限"})

    code = f"{secrets.randbelow(1000000):06d}"
    row = VerificationCode(
        account=acct, channel=channel, purpose=purpose,
        code_hash=_hash_code(code, acct, purpose),
        expires_at=now + timedelta(minutes=CODE_TTL_MINUTES),
        attempts=0, request_ip=request_ip,
    )
    db.add(row)
    try:
        await sender_for(channel, db).send(acct, code, purpose)
    except HTTPException:
        await db.commit()   # 失败也计入限频，避免无限重试绕过 60s 冷却
        raise
    except MailConfigError as e:
        await db.commit()   # 同上
        raise HTTPException(
            status_code=500,
            detail={"code": "MAIL_SEND_FAILED", "message": str(e)},
        ) from e
    await db.commit()
    logger.info("VERIFICATION_CODE_SENT account=%s purpose=%s channel=%s", acct, purpose, channel)
    return COOLDOWN_SECONDS


async def verify_code(db: AsyncSession, *, account: str, code: str, purpose: str) -> str:
    """校验成功返回一次性 reset_token（5 分钟），失败抛 400/404。"""
    acct = account.strip().lower()
    row = (
        await db.execute(
            select(VerificationCode).where(
                VerificationCode.account == acct,
                VerificationCode.purpose == purpose,
                VerificationCode.used_at.is_(None),
            ).order_by(VerificationCode.created_at.desc()).limit(1)
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail={"code": "CODE_NOT_FOUND", "message": "验证码不存在或已使用"})
    now = datetime.now(timezone.utc)
    if row.expires_at < now:
        raise HTTPException(status_code=400, detail={"code": "CODE_EXPIRED", "message": "验证码已过期"})
    if row.attempts >= MAX_ATTEMPTS:
        raise HTTPException(status_code=400, detail={"code": "CODE_EXHAUSTED", "message": "验证码尝试次数已用完"})
    if row.code_hash != _hash_code(code, acct, purpose):
        await db.execute(update(VerificationCode).where(VerificationCode.id == row.id).values(attempts=row.attempts + 1))
        await db.commit()
        raise HTTPException(status_code=400, detail={"code": "CODE_INVALID", "message": "验证码错误"})
    await db.execute(update(VerificationCode).where(VerificationCode.id == row.id).values(used_at=now))
    await db.commit()
    from app.main import jwt_service  # 延迟导入避免循环依赖
    exp = now + timedelta(minutes=RESET_TOKEN_MINUTES)
    token = jwt.encode(
        {"sub": acct, "purpose": purpose, "iat": int(now.timestamp()), "exp": int(exp.timestamp())},
        jwt_service.key_manager.get_current_key().private_key,
        algorithm="RS256",
        headers={"kid": jwt_service.key_manager.get_current_key().kid},
    )
    return token


def decode_reset_token(token: str, *, account: str, purpose: str) -> bool:
    from app.main import jwt_service
    try:
        payload = jwt_service.verify_token(token)
    except ValueError:
        return False
    return payload.get("sub") == account.strip().lower() and payload.get("purpose") == purpose
