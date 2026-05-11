from fastapi import APIRouter
from sqlalchemy import text

from app.infra.database import AsyncSessionLocal
from app.infra.qdrant import get_qdrant
from app.schemas.health import HealthResponse, ServiceStatus

router = APIRouter(tags=["Health"])


@router.get("/ping")
async def ping() -> dict[str, str]:
    return {"status": "ok", "message": "ping pong"}


# Health check basico
@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    postgres_status = "ok"
    qdrant_status = "ok"

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as e:
        postgres_status = str(e)

    try:
        get_qdrant().get_collections()
    except Exception as e:
        qdrant_status = str(e)

    services = ServiceStatus(postgres=postgres_status, qdrant=qdrant_status)
    overall = "ok" if services.postgres == "ok" and services.qdrant == "ok" else "degraded"

    return HealthResponse(status=overall, services=services)
 