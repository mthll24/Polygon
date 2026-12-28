"""HTTP API. Здоровье, доступ, квоты и образы."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.analytics.api import router as analytics_router
from app.analytics.collector import watchdog
from app.api.admin_gate import AdminGateMiddleware
from app.api.admin_notifications import router as admin_notifications_router
from app.api.admin_quotas import router as admin_router
from app.api.apps import router as apps_router
from app.api.notifications import router as notifications_router
from app.api.prompts import router as prompts_router
from app.api.sessions import router as sessions_router
from app.api.shared_folders import router as folders_router
from app.auth.csrf import PlatformHeaderMiddleware
from app.config import Settings, load_settings
from app.events import RequestLog
from app.images.admin import router as images_admin_router
from app.images.paths import ensure_uploads_root
from app.images.router import router as images_router
from app.images.tus import router as tus_router
from app.runtime.pg_gateway import gateway
from app.worker_health import healthy

# Импорт модуля — точка входа uvicorn: отказ конфигурации здесь, до bind.
settings: Settings = load_settings()


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    ensure_uploads_root()
    async with gateway.listen():
        stop = Event()
        Thread(target=watchdog, args=(stop,), daemon=True, name="analytics-watchdog").start()
        try:
            yield
        finally:
            stop.set()


app = FastAPI(
    title="DUMP",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=_lifespan,
)
app.add_middleware(PlatformHeaderMiddleware)
app.add_middleware(AdminGateMiddleware)
app.add_middleware(RequestLog)
app.include_router(sessions_router)
app.include_router(notifications_router)
app.include_router(admin_notifications_router)
app.include_router(images_admin_router)
app.include_router(apps_router)
app.include_router(analytics_router)
app.include_router(prompts_router)
app.include_router(folders_router)
app.include_router(images_router)
app.include_router(tus_router)
# Includes the fallback for unknown /api/admin/* paths. Keep it last.
app.include_router(admin_router)


def _database_ok(database_url: str) -> bool:
    try:
        engine = create_engine(
            database_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": 3},
        )
    except Exception:
        return False
    try:
        with engine.connect() as connection:
            value = connection.execute(text("SELECT 1")).scalar_one()
        return value == 1
    except Exception:
        return False
    finally:
        engine.dispose()


@app.get("/api/health/worker")
def worker_health() -> JSONResponse:
    if healthy():
        return JSONResponse(status_code=200, content={"status": "ok"})
    return JSONResponse(status_code=503, content={"status": "unavailable"})


@app.get("/api/health")
def get_health() -> JSONResponse:
    if _database_ok(settings.database_url):
        return JSONResponse(status_code=200, content={"status": "ok"})
    return JSONResponse(status_code=503, content={"status": "unavailable"})
