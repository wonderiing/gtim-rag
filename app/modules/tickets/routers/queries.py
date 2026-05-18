import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.tickets import service as tickets_service
from app.modules.tickets.schemas.common import TicketResponse
from app.modules.tickets.schemas.queries import (
    ChatMessageResponse,
    TicketDateField,
    TicketFullResponse,
    TicketListOrder,
    TicketListResponse,
    TicketStatus,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("", response_model=TicketListResponse)
async def list_tickets(
    status: list[TicketStatus] | None = Query(
        None,
        description=(
            "Filtra por estado. Repetir el query param para combinar varios "
            "(ej. ?status=open&status=escalated)."
        ),
    ),
    customer_id: str | None = Query(None),
    date_field: TicketDateField = Query(
        TicketDateField.CREATED_AT,
        description="Columna de fecha sobre la que aplican since/until y el orden.",
    ),
    since: datetime | None = Query(None),
    until: datetime | None = Query(None),
    q: str | None = Query(
        None,
        min_length=1,
        max_length=200,
        description="Búsqueda ILIKE sobre error_summary y resolution_summary.",
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    order: TicketListOrder = Query(TicketListOrder.DESC),
    db: AsyncSession = Depends(get_db),
) -> TicketListResponse:
    """Listado paginado de tickets para el dashboard. Filtros combinables; el
    frontend usa las mismas rutas para las pestañas 'cerrados', 'elevados' y
    'por fecha' variando los query params."""
    items, total = await tickets_service.list_tickets(
        db,
        statuses=[s.value for s in status] if status else None,
        customer_id=customer_id,
        date_field=date_field.value,
        since=since,
        until=until,
        q=q,
        limit=limit,
        offset=offset,
        order=order.value,
    )
    return TicketListResponse(
        items=[TicketResponse.model_validate(t) for t in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/by-customer/{customer_id}/active", response_model=TicketResponse | None)
async def get_active_ticket_by_customer(
    customer_id: str,
    db: AsyncSession = Depends(get_db),
) -> TicketResponse | None:
    """Devuelve el ticket vigente (open o escalated) del cliente, o `null` si no hay.

    Pensado para que n8n decida el flujo antes de responder: si el ticket está
    elevado, no llama a /chat — ofrece botones para continuar el caso o iniciar
    uno nuevo. Devuelve 200 con cuerpo `null` para evitar manejar 404 en n8n."""
    ticket = await tickets_service.find_active_ticket_by_customer(db, customer_id)
    if ticket is None:
        return None
    return TicketResponse.model_validate(ticket)


@router.get("/{ticket_id}/full", response_model=TicketFullResponse)
async def get_ticket_full(
    ticket_id: str,
    db: AsyncSession = Depends(get_db),
) -> TicketFullResponse:
    """Devuelve el ticket junto con todo su historial cronológico. Pensado para
    la vista de detalle del frontend: una sola call por ticket."""
    result = await tickets_service.get_ticket_with_messages(db, ticket_id)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado",
        )
    ticket, messages = result
    return TicketFullResponse(
        ticket=TicketResponse.model_validate(ticket),
        messages=[ChatMessageResponse.model_validate(m) for m in messages],
    )


@router.get("/{ticket_id}", response_model=TicketResponse)
async def get_ticket(
    ticket_id: str,
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    ticket = await tickets_service.get_ticket(db, ticket_id)
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado",
        )
    return TicketResponse.model_validate(ticket)
