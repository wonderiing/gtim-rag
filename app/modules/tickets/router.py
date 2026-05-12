import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_api_key
from app.core.database import get_db
from app.modules.tickets import service as tickets_service
from app.modules.tickets.schemas import (
    AutoCloseRequest,
    AutoCloseResponse,
    CloseTicketRequest,
    IntentCheckRequest,
    IntentCheckResponse,
    TicketResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/tickets",
    tags=["Tickets"],
    dependencies=[Depends(require_api_key)],
)


@router.post("/check-resolution", response_model=IntentCheckResponse)
async def check_resolution(payload: IntentCheckRequest) -> IntentCheckResponse:
    """Clasifica si un mensaje del usuario indica intención de cerrar el ticket.
    Endpoint stateless: no toca BD, solo evalúa el texto."""
    try:
        resolved, reason = await tickets_service.classify_resolution_intent(
            payload.message
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error clasificando intención: {e}",
        ) from e
    return IntentCheckResponse(resolved=resolved, reason=reason)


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


@router.post("/{ticket_id}/close", response_model=TicketResponse)
async def close_ticket(
    ticket_id: str,
    payload: CloseTicketRequest,
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    try:
        ticket = await tickets_service.close_ticket(
            db, ticket_id, reason=payload.reason.value
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al cerrar el ticket: {e}",
        ) from e

    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado",
        )
    return TicketResponse.model_validate(ticket)


@router.post("/by-customer/{customer_id}/close", response_model=TicketResponse)
async def close_open_ticket_for_customer(
    customer_id: str,
    payload: CloseTicketRequest,
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    """Cierra el ticket abierto del cliente. Útil cuando el consumidor (n8n, frontend)
    solo conoce el customer_id (p. ej. wa_id) y no el UUID del ticket."""
    open_ticket = await tickets_service.find_open_ticket_by_customer(db, customer_id)
    if open_ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No hay ticket abierto para este cliente",
        )

    try:
        closed = await tickets_service.close_ticket(
            db, open_ticket.id, reason=payload.reason.value
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al cerrar el ticket: {e}",
        ) from e

    if closed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado",
        )
    return TicketResponse.model_validate(closed)


@router.post("/auto-close-stale", response_model=AutoCloseResponse)
async def auto_close_stale(
    payload: AutoCloseRequest,
    db: AsyncSession = Depends(get_db),
) -> AutoCloseResponse:
    try:
        closed = await tickets_service.auto_close_stale(
            db, inactivity_minutes=payload.inactivity_minutes
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error en auto-close: {e}",
        ) from e
    return AutoCloseResponse(closed=closed)
