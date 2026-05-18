from fastapi import APIRouter, Depends

from app.core.auth import require_api_key
from app.modules.tickets.routers import (
    intents_router,
    lifecycle_router,
    queries_router,
)

router = APIRouter(
    tags=["Tickets"],
    dependencies=[Depends(require_api_key)],
)

router.include_router(intents_router, prefix="/tickets")
router.include_router(queries_router, prefix="/tickets")
router.include_router(lifecycle_router, prefix="/tickets")
