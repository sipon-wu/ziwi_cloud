from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.core.rsa_key_manager import RSAKeyManager
from app.core.jwt_service import JWTService
from app.core.database import engine
from app.models import Base
from app.api import api_router

key_manager: Optional[RSAKeyManager] = None
jwt_service: Optional[JWTService] = None


def get_key_manager() -> RSAKeyManager:
    assert key_manager is not None, "key_manager not initialized"
    return key_manager


def get_jwt_service() -> JWTService:
    assert jwt_service is not None, "jwt_service not initialized"
    return jwt_service


@asynccontextmanager
async def lifespan(app: FastAPI):
    global key_manager, jwt_service
    km = RSAKeyManager(keys_dir=settings.key_dir)
    key_manager = km
    jwt_service = JWTService(km)
    # Phase 1 fallback: create tables on startup (alembic/versions is empty).
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 轻量列迁移：create_all 不会给已存在表加新列（v1.2 license 字段：tier/seats/deploy_mode/license_key）
        if engine.dialect.name == "postgresql":
            from sqlalchemy import text
            for ddl in (
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS tier VARCHAR(32)",
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS seats INTEGER",
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS deploy_mode VARCHAR(16) NOT NULL DEFAULT 'saas'",
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS license_key TEXT",
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS license_key_issued_at TIMESTAMPTZ",
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS domain VARCHAR(255)",
                "ALTER TABLE license_tickets ADD COLUMN IF NOT EXISTS max_account_sets INTEGER NOT NULL DEFAULT 10",
                "ALTER TABLE platform_users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS phone VARCHAR(32)",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS org VARCHAR(128)",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS application VARCHAR(32) NOT NULL DEFAULT 'default'",
                "ALTER TABLE users DROP CONSTRAINT IF EXISTS users_email_key",
                "DROP INDEX IF EXISTS ix_users_email",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_application_email ON users (application, lower(email))",
            ):
                await conn.execute(text(ddl))
    yield


app = FastAPI(title="cloud.ziwi.cn IdP", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins.split(",") if settings.cors_origins != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
