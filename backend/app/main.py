"""HTTP API. Здоровье и маршруты доступа."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.api.admin_gate import AdminGateMiddleware
from app.api.admin_quotas import router as admin_router
from app.api.sessions import router as sessions_router
from app.auth.csrf import PlatformHeaderMiddleware
from app.config import Settings, load_settings

# Импорт модуля — точка входа uvicorn: отказ конфигурации здесь, до bind.
settings: Settings = load_settings()

app = FastAPI(title="DUMP", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(PlatformHeaderMiddleware)
app.add_middleware(AdminGateMiddleware)
app.include_router(sessions_router)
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


@app.get("/api/health")
def get_health() -> JSONResponse:
    if _database_ok(settings.database_url):
        return JSONResponse(status_code=200, content={"status": "ok"})
    return JSONResponse(status_code=503, content={"status": "unavailable"})
