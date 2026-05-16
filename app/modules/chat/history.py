import uuid
from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.chat.model import ChatMessage
from app.modules.tickets.model import Ticket


async def get_or_create_open_ticket(
    db: AsyncSession,
    customer_id: str,
    channel: str | None = None,
) -> str:
    """Devuelve el id del ticket vigente para el cliente; si no hay, crea uno nuevo con UUID.

    Considera vigente tanto `open` como `escalated`: cuando el ticket está elevado
    seguimos queriendo asociar mensajes del cliente a él (para que L2 vea todo
    el flujo y para que el chat haga short-circuit), no abrir uno nuevo."""
    query = (
        select(Ticket.id)
        .where(Ticket.customer_id == customer_id)
        .where(Ticket.status.in_(("open", "escalated")))
        .order_by(Ticket.created_at.desc())
        .limit(1)
    )
    existing = (await db.execute(query)).scalar_one_or_none()
    if existing is not None:
        return existing

    new_id = str(uuid.uuid4())
    db.add(
        Ticket(
            id=new_id,
            customer_id=customer_id,
            channel=channel,
            last_user_activity_at=datetime.now(timezone.utc),
        )
    )
    await db.commit()
    return new_id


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
