"""事务邮件服务：Fernet 加密授权码 + SMTP 发送。

安全约定：
- 授权码只以 Fernet 密文落库，永不返回明文、不写日志；
- CLOUD_SECRET_ENC_KEY 缺失时保存配置直接拒绝，不降级、不用默认密钥；
- 发送走 smtplib + SSL(465)，用 asyncio.to_thread 避免阻塞事件循环。
"""
import asyncio
import logging
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.platform import MailSettings

logger = logging.getLogger(__name__)


class MailConfigError(RuntimeError):
    """配置缺失/无效，调用方应转成 4xx/5xx 明确错误。"""


def _fernet() -> Fernet:
    key = settings.secret_enc_key
    if not key:
        raise MailConfigError("CLOUD_SECRET_ENC_KEY 未配置：请先在 /opt/cloud-secrets/.env 设置后重启")
    try:
        return Fernet(key.encode() if isinstance(key, str) else key)
    except Exception as e:
        raise MailConfigError(f"CLOUD_SECRET_ENC_KEY 无效（需 32 字节 base64）: {e}") from e


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as e:
        raise MailConfigError("授权码密文无法解密（密钥可能已轮换）") from e


async def get_mail_settings(db: AsyncSession) -> Optional[MailSettings]:
    return (await db.execute(select(MailSettings).limit(1))).scalars().first()


async def save_mail_settings(
    db: AsyncSession, *, host: str, port: int, user: str, secret: Optional[str],
    from_address: str, updated_by
) -> MailSettings:
    row = await get_mail_settings(db)
    if row is None:
        row = MailSettings()
        db.add(row)
    row.smtp_host = host.strip()
    row.smtp_port = int(port)
    row.smtp_user = user.strip()
    row.from_address = from_address.strip()
    if secret:
        row.password_enc = encrypt_secret(secret)
    if not row.password_enc:
        raise MailConfigError("授权码不能为空")
    row.updated_by = updated_by
    row.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(row)
    return row


def _send_sync(*, host: str, port: int, user: str, secret: str, from_addr: str, to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to
    msg.set_content(body)
    with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
        smtp.login(user, secret)
        smtp.send_message(msg)


async def send_mail(
    db: AsyncSession, *, to: str, subject: str, body: str,
    override: Optional[dict] = None,
) -> None:
    """发送事务邮件。override 仅用于「测试发信」（用当前表单值，不落库）。"""
    row = await get_mail_settings(db)
    if override:
        host = str(override.get("smtp_host") or "").strip()
        port = int(override.get("smtp_port") or 465)
        user = str(override.get("smtp_user") or "").strip()
        plain = str(override.get("password") or "")
        from_addr = str(override.get("from_address") or "").strip()
        if not plain and row and row.password_enc:
            # 表单不回明文：测试发信未重输授权码时，沿用已存密文解密
            plain = decrypt_secret(row.password_enc)
    else:
        if not row or not row.password_enc:
            raise MailConfigError("邮件设置未配置")
        host, port, user, from_addr = row.smtp_host, row.smtp_port, row.smtp_user, row.from_address
        plain = decrypt_secret(row.password_enc)
    if not all([host, user, plain, from_addr, to]):
        raise MailConfigError("邮件设置不完整（host/user/password/from/to 均必填）")
    try:
        await asyncio.to_thread(
            _send_sync, host=host, port=port, user=user, secret=plain,
            from_addr=from_addr, to=to, subject=subject, body=body,
        )
    except Exception as e:
        logger.warning("MAIL_SEND_FAILED type=%s to=%s", type(e).__name__, to)
        raise MailConfigError(f"发信失败: {type(e).__name__}: {e}") from e
