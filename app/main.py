from dotenv import load_dotenv

load_dotenv()

import asyncio
import logging  
from contextlib import asynccontextmanager  

from fastapi import FastAPI  
from fastapi.middleware.cors import CORSMiddleware  

from app.core.database import init_db  
from app.modules.chat.router import router as chat_router  
from app.modules.health.router import router as health_router  
from app.modules.rag.retriever import warmup  
from app.modules.rag.router import documents_router, query_router  
from app.modules.tickets.router import router as tickets_router  

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await asyncio.to_thread(warmup)
    yield


app = FastAPI(title="Chatbot Soporte API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(query_router)
app.include_router(documents_router)
app.include_router(chat_router)
app.include_router(tickets_router)
