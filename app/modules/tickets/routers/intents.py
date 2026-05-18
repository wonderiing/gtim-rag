import logging

from fastapi import APIRouter, HTTPException, status

from app.modules.tickets import llm as tickets_llm
from app.modules.tickets.schemas.intents import (
    EscalationCheckRequest,
    EscalationCheckResponse,
    IntentCheckRequest,
    IntentCheckResponse,
    IntentClassifyRequest,
    IntentClassifyResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter()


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
