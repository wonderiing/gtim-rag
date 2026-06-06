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


async def load_shown_chunk_ids(db: AsyncSession, ticket_id: str) -> set[str]:
    """Fingerprints de los chunks ya mostrados al cliente en este ticket.

    Se leen del `meta` de los mensajes del asistente (clave `chunk_ids`). Sirve
    para que el retriever excluya en follow-ups los chunks que el usuario ya
    leyó y evitar respuestas redundantes."""
    query = (
        select(ChatMessage.meta)
        .where(ChatMessage.ticket_id == ticket_id)
        .where(ChatMessage.role == "assistant")
        .where(ChatMessage.meta.isnot(None))
    )
    rows = (await db.execute(query)).scalars().all()
    shown: set[str] = set()
    for meta in rows:
        ids = meta.get("chunk_ids") if isinstance(meta, dict) else None
        if isinstance(ids, list):
            shown.update(str(cid) for cid in ids)
    return shown


async def append_messages(
    db: AsyncSession,
    ticket_id: str,
    messages: Sequence[tuple[str, str]],
    metas: Sequence[dict | None] | None = None,
) -> None:
    """Persiste pares (role, content) asociados al ticket. Bumpea last_user_activity_at si hay mensaje de usuario.

    `metas`, si se pasa, debe estar alineado posicionalmente con `messages` y
    cada entrada (dict o None) se guarda en la columna `meta` del mensaje
    correspondiente — usado para registrar los `chunk_ids` de cada respuesta."""
    if not messages:
        return
    if metas is not None and len(metas) != len(messages):
        raise ValueError("metas debe estar alineado con messages")
    meta_seq = metas if metas is not None else [None] * len(messages)
    db.add_all(
        ChatMessage(ticket_id=ticket_id, role=role, content=content, meta=meta)
        for (role, content), meta in zip(messages, meta_seq)
    )
    if any(role == "user" for role, _ in messages):
        await db.execute(
            update(Ticket)
            .where(Ticket.id == ticket_id)
            .values(last_user_activity_at=func.now())
        )
    await db.commit()
