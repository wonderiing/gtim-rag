import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_api_key
from app.core.database import get_db
from app.modules.tickets import llm as tickets_llm
from app.modules.tickets import service as tickets_service
from app.modules.tickets.schemas import (
    AutoCloseRequest,
    AutoCloseResponse,
    CloseTicketRequest,
    EscalateByCustomerRequest,
    EscalateTicketRequest,
    EscalationCheckRequest,
    EscalationCheckResponse,
    IntentCheckRequest,
    IntentCheckResponse,
    IntentClassifyRequest,
    IntentClassifyResponse,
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
        resolved, reason = await tickets_llm.classify_resolution_intent(
            payload.message
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error clasificando intención: {e}",
        ) from e
    return IntentCheckResponse(resolved=resolved, reason=reason)


@router.post("/check-escalation", response_model=EscalationCheckResponse)
async def check_escalation(payload: EscalationCheckRequest) -> EscalationCheckResponse:
    """Clasifica si un mensaje del usuario solicita ser atendido por un agente humano.
    Endpoint stateless: no toca BD, solo evalúa el texto."""
    try:
        escalate, reason = await tickets_llm.classify_escalation_intent(
            payload.message
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error clasificando intención: {e}",
        ) from e
    return EscalationCheckResponse(escalate=escalate, reason=reason)


@router.post("/classify-intent", response_model=IntentClassifyResponse)
async def classify_intent(payload: IntentClassifyRequest) -> IntentClassifyResponse:
    """Clasifica en una sola llamada cierre y elevación. Stateless.

    Pensado para orquestadores (n8n) que antes hacían dos round-trips a
    `/check-resolution` y `/check-escalation`. Internamente ejecuta ambos
    clasificadores en paralelo y reusa sus pre-filtros de keywords."""
    try:
        (resolved, resolution_reason), (
            escalate,
            escalation_reason,
        ) = await tickets_llm.classify_intent(payload.message)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error clasificando intención: {e}",
        ) from e
    return IntentClassifyResponse(
        resolved=resolved,
        escalate=escalate,
        resolution_reason=resolution_reason,
        escalation_reason=escalation_reason,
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
    active_ticket = await tickets_service.find_active_ticket_by_customer(db, customer_id)
    if active_ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No hay ticket vigente para este cliente",
        )

    try:
        closed = await tickets_service.close_ticket(
            db, active_ticket.id, reason=payload.reason.value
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


@router.post("/{ticket_id}/escalate", response_model=TicketResponse)
async def escalate_ticket(
    ticket_id: str,
    payload: EscalateTicketRequest,
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    """Eleva un ticket a L2. Extrae error/intento de resolución del historial y
    marca el ticket como elevado. Idempotente: re-llamar no re-extrae."""
    try:
        ticket = await tickets_service.escalate_ticket(
            db, ticket_id, reason=payload.reason.value
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al elevar el ticket: {e}",
        ) from e

    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado",
        )
    return TicketResponse.model_validate(ticket)


@router.post("/by-customer/{customer_id}/escalate", response_model=TicketResponse)
async def escalate_open_ticket_for_customer(
    customer_id: str,
    payload: EscalateByCustomerRequest,
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    """Eleva el ticket abierto del cliente; si no existe, lo crea. Útil cuando el
    consumidor (n8n, frontend) solo conoce el customer_id y queremos que la elevación
    cubra también la primera interacción del usuario.

    Si `message` viene en el body, se persiste en el historial antes de extraer,
    para que L2 vea exactamente lo que el usuario pidió al solicitar humano."""
    try:
        ticket = await tickets_service.escalate_or_create_for_customer(
            db,
            customer_id=customer_id,
            reason=payload.reason.value,
            channel=payload.channel,
            message=payload.message,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al elevar el ticket: {e}",
        ) from e

    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado",
        )
    return TicketResponse.model_validate(ticket)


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
