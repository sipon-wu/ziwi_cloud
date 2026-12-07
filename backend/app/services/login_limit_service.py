"""登录失败限频（P1-1）：多实例安全的窗口计数。

窗口按 WINDOW_SECONDS 对齐，用唯一键 (application, email, window_start) 保证
多实例共享同一计数；PG 走原子 upsert，其它方言回退到读改写。
"""
from datetime import datetime, timezone
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.platform import LoginAttempt

WINDOW_SECONDS = 900   # 15 分钟
MAX_FAILS = 5          # 窗口内最多 5 次失败


def _window(now: datetime | None = None) -> int:
    ts = (now or datetime.now(timezone.utc)).timestamp()
    return int(ts // WINDOW_SECONDS)


def _remaining(now: datetime | None = None) -> int:
    ts = (now or datetime.now(timezone.utc)).timestamp()
    return int(WINDOW_SECONDS - (ts % WINDOW_SECONDS)) + 1


async def lock_state(
    db: AsyncSession, *, application: str, email: str
) -> tuple[bool, int]:
    """返回 (是否锁定, 剩余秒数)。"""
    row = (
        await db.execute(
            select(LoginAttempt).where(
                LoginAttempt.application == application,
                LoginAttempt.email == email.strip().lower(),
                LoginAttempt.window_start == _window(),
            )
        )
    ).scalars().first()
    if not row or row.fail_count < MAX_FAILS:
        return False, 0
    return True, _remaining()


async def record_failure(
    db: AsyncSession, *, application: str, email: str
) -> int:
    """原子 +1，返回当前窗口失败次数。"""
    now = datetime.now(timezone.utc)
    win = _window(now)
    em = email.strip().lower()
    dialect = ""
    try:
        dialect = db.get_bind().dialect.name
    except Exception:
        dialect = ""

    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        stmt = (
            pg_insert(LoginAttempt)
            .values(application=application, email=em, window_start=win, fail_count=1, updated_at=now)
            .on_conflict_do_update(
                index_elements=["application", "email", "window_start"],
                set_={"fail_count": LoginAttempt.fail_count + 1, "updated_at": now},
            )
            .returning(LoginAttempt.fail_count)
        )
        cnt = (await db.execute(stmt)).scalar_one()
    else:
        row = (
            await db.execute(
                select(LoginAttempt).where(
                    LoginAttempt.application == application,
                    LoginAttempt.email == em,
                    LoginAttempt.window_start == win,
                )
            )
        ).scalars().first()
        if row:
            row.fail_count += 1
            row.updated_at = now
            cnt = row.fail_count
        else:
            db.add(LoginAttempt(application=application, email=em, window_start=win, fail_count=1))
            cnt = 1
    await db.commit()
    return int(cnt)


async def clear_failures(
    db: AsyncSession, *, application: str, email: str
) -> None:
    await db.execute(
        delete(LoginAttempt).where(
            LoginAttempt.application == application,
            LoginAttempt.email == email.strip().lower(),
            LoginAttempt.window_start == _window(),
        )
    )
    await db.commit()
