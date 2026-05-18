import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func as sa_func
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.chat import history as chat_history
from app.modules.chat.model import ChatMessage
from app.modules.tickets.llm import extract_error_solution
from app.modules.tickets.model import Ticket

logger = logging.getLogger(__name__)

STATUS_OPEN = "open"
STATUS_ESCALATED = "escalated"
STATUS_CLOSED = "closed"
STATUS_ACTIVE = (STATUS_OPEN, STATUS_ESCALATED)


_DATE_FIELDS = {
    "created_at": Ticket.created_at,
    "closed_at": Ticket.closed_at,
    "escalated_at": Ticket.escalated_at,
    "last_user_activity_at": Ticket.last_user_activity_at,
}


async def list_tickets(
    db: AsyncSession,
    *,
    statuses: list[str] | None,
    customer_id: str | None,
    date_field: str,
    since: datetime | None,
    until: datetime | None,
    q: str | None,
    limit: int,
    offset: int,
    order: str,
) -> tuple[list[Ticket], int]:
    """Lista tickets con filtros para el dashboard.

    `date_field` selecciona la columna sobre la cual aplicar `since`/`until` y el
    orden, para que las pestañas "cerrados" / "elevados" ordenen por la fecha
    relevante al estado y no por `created_at`.
    """
    column = _DATE_FIELDS[date_field]

    filters = []
    if statuses:
        filters.append(Ticket.status.in_(statuses))
    if customer_id:
        filters.append(Ticket.customer_id == customer_id)
    if since is not None:
        filters.append(column >= since)
    if until is not None:
        filters.append(column <= until)
    if q:
        pattern = f"%{q}%"
        filters.append(
            or_(
                Ticket.error_summary.ilike(pattern),
                Ticket.resolution_summary.ilike(pattern),
            )
        )

    base = select(Ticket).where(*filters)
    ordering = column.desc() if order == "desc" else column.asc()
    # Tie-breaker estable por id para paginación determinista cuando la fecha
    # es null o se repite.
    paged = base.order_by(ordering, Ticket.id.asc()).limit(limit).offset(offset)

    items = list((await db.execute(paged)).scalars().all())

    total = (
        await db.execute(select(sa_func.count()).select_from(base.subquery()))
    ).scalar_one()

    return items, int(total)


async def get_ticket_with_messages(
    db: AsyncSession, ticket_id: str
) -> tuple[Ticket, list[ChatMessage]] | None:
    """Devuelve el ticket junto con todo su historial cronológico. None si no existe."""
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        return None
    messages = await _load_history(db, ticket_id)
    return ticket, messages


async def find_active_ticket_by_customer(
    db: AsyncSession, customer_id: str
) -> Ticket | None:
    """Devuelve el ticket vigente más reciente para un cliente, o None si no hay.

    'Vigente' = no cerrado. Incluye tanto `open` como `escalated`, porque
    desde el punto de vista del cliente ambos son "su ticket actual": el bot
    short-circuitea uno elevado, pero sigue siendo el mismo hilo."""
    query = (
        select(Ticket)
        .where(Ticket.customer_id == customer_id)
        .where(Ticket.status.in_(STATUS_ACTIVE))
        .order_by(Ticket.created_at.desc())
        .limit(1)
    )
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def _load_history(db: AsyncSession, ticket_id: str) -> list[ChatMessage]:
    query = (
        select(ChatMessage)
        .where(ChatMessage.ticket_id == ticket_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_ticket(db: AsyncSession, ticket_id: str) -> Ticket | None:
    return await db.get(Ticket, ticket_id)


def is_escalated(ticket: Ticket) -> bool:
    return ticket.escalated_at is not None


async def _apply_extracted_summaries(ticket: Ticket, history: list[ChatMessage]) -> None:
    """Extrae error/solución del historial y los persiste en el ticket solo si el LLM
    devolvió contenido. No sobrescribe resúmenes previos con cadena vacía."""
    error, solucion = await extract_error_solution(history)
    if error:
        ticket.error_summary = error
    if solucion:
        ticket.resolution_summary = solucion


async def close_ticket(
    db: AsyncSession, ticket_id: str, reason: str
) -> Ticket | None:
    """Cierra un ticket: extrae error/solución del historial vía LLM y persiste."""
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        return None
    if ticket.status == STATUS_CLOSED:
        return ticket

    history = await _load_history(db, ticket_id)
    await _apply_extracted_summaries(ticket, history)

    ticket.status = STATUS_CLOSED
    ticket.closed_at = datetime.now(timezone.utc)
    ticket.resolved_by = reason

    await db.commit()
    await db.refresh(ticket)
    logger.info(
        "ticket %s closed reason=%s error=%r solucion=%r",
        ticket_id,
        reason,
        (ticket.error_summary or "")[:80],
        (ticket.resolution_summary or "")[:80],
    )
    return ticket


async def escalate_ticket(
    db: AsyncSession, ticket_id: str, reason: str
) -> Ticket | None:
    """Eleva un ticket a L2: extrae error/intento de resolución del historial vía LLM y persiste.

    Idempotente: si ya está elevado, devuelve el ticket sin re-extraer.
    No eleva tickets cerrados (devuelve el ticket sin cambios).
    """
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        return None
    if ticket.status == STATUS_CLOSED:
        return ticket
    if is_escalated(ticket):
        return ticket

    history = await _load_history(db, ticket_id)
    await _apply_extracted_summaries(ticket, history)

    ticket.status = STATUS_ESCALATED
    ticket.escalated_at = datetime.now(timezone.utc)
    ticket.escalation_reason = reason

    await db.commit()
    await db.refresh(ticket)
    logger.info(
        "ticket %s escalated reason=%s error=%r intento=%r",
        ticket_id,
        reason,
        (ticket.error_summary or "")[:80],
        (ticket.resolution_summary or "")[:80],
    )
    return ticket


async def escalate_or_create_for_customer(
    db: AsyncSession,
    customer_id: str,
    reason: str,
    channel: str | None,
    message: str | None,
) -> Ticket | None:
    """Eleva el ticket abierto del cliente; si no existe, crea uno.

    Si se provee `message`, lo persiste en el historial antes de extraer, para que
    L2 vea la petición que disparó la elevación. Idempotente respecto al estado
    de elevación.
    """
    ticket_id = await chat_history.get_or_create_open_ticket(
        db, customer_id=customer_id, channel=channel
    )

    if message:
        await chat_history.append_messages(db, ticket_id, [("user", message)])

    return await escalate_ticket(db, ticket_id, reason=reason)


async def auto_close_stale(
    db: AsyncSession, inactivity_minutes: int
) -> list[str]:
    """Cierra los tickets abiertos sin actividad de usuario más allá del umbral.

    No toca tickets elevados: esos los cierra L2 cuando termine de atenderlos."""
    threshold = datetime.now(timezone.utc) - timedelta(minutes=inactivity_minutes)
    query = (
        select(Ticket.id)
        .where(Ticket.status == STATUS_OPEN)
        .where(Ticket.last_user_activity_at.is_not(None))
        .where(Ticket.last_user_activity_at < threshold)
    )
    stale_ids = list((await db.execute(query)).scalars().all())

    closed: list[str] = []
    for tid in stale_ids:
        ticket = await close_ticket(db, tid, reason="timeout")
        if ticket is not None and ticket.status == STATUS_CLOSED:
            closed.append(tid)
    return closed
