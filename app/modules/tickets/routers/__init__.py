from app.modules.tickets.routers.intents import router as intents_router
from app.modules.tickets.routers.lifecycle import router as lifecycle_router
from app.modules.tickets.routers.queries import router as queries_router

__all__ = ["intents_router", "queries_router", "lifecycle_router"]
