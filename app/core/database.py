from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

engine = create_async_engine(settings.DATABASE_URL, echo=False)

AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Crea las tablas registradas en `Base.metadata` si no existen.

    Importa los modelos de cada módulo para que se registren en `Base.metadata`
    antes de crear las tablas.
    """
    from app.modules.chat.model import ChatMessage  # noqa: F401
    from app.modules.tickets.model import Ticket    # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
