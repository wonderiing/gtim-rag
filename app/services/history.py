from collections.abc import Sequence

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ChatMessage, Ticket


async def ensure_ticket(
    db: AsyncSession,
    ticket_id: str,
    customer_id: str | None = None,
    channel: str | None = None,
) -> None:
    """Crea el ticket si no existe."""
    query = (
        insert(Ticket)
        .values(
            id=ticket_id,
            customer_id=customer_id,
            channel=channel,
            last_user_activity_at=func.now(),
        )
        .on_conflict_do_nothing(index_elements=[Ticket.id])
    )
    await db.execute(query)
    await db.commit()


async def load_messages(
    db: AsyncSession,
    ticket_id: str,
    limit: int = 20,
) -> list[ChatMessage]:
    """Devuelve los últimos mensajes del ticket en orden cronológico basandose en limit."""
    query = (
        select(ChatMessage)
        .where(ChatMessage.ticket_id == ticket_id)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    rows = result.scalars().all()
    return list(reversed(rows))


async def append_messages(
    db: AsyncSession,
    ticket_id: str,
    messages: Sequence[tuple[str, str]],
) -> None:
    """Persiste pares (role, content) asociados al ticket. Bumpea last_user_activity_at si hay mensaje de usuario."""
    if not messages:
        return
    db.add_all(
        ChatMessage(ticket_id=ticket_id, role=role, content=content)
        for role, content in messages
    )
    if any(role == "user" for role, _ in messages):
        await db.execute(
            update(Ticket)
            .where(Ticket.id == ticket_id)
            .values(last_user_activity_at=func.now())
        )
    await db.commit()
