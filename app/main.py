import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import documents, health, query
from app.services.retriever import warmup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(warmup)
    yield


app = FastAPI(title="Chatbot Soporte API", lifespan=lifespan)

app.include_router(health.router)
app.include_router(documents.router)
app.include_router(query.router)
