from enum import Enum

from pydantic import BaseModel, Field


class CloseReason(str, Enum):
    USER_CONFIRMED = "user_confirmed"
    USER_REQUESTED_NEW = "user_requested_new"
    TIMEOUT = "timeout"
    AGENT = "agent"
    MANUAL = "manual"


class EscalationReason(str, Enum):
    USER_REQUESTED = "user_requested"
    LOW_CONFIDENCE = "low_confidence"
    AGENT = "agent"
    MANUAL = "manual"


class CloseTicketRequest(BaseModel):
    reason: CloseReason = Field(
        CloseReason.MANUAL, description="Motivo del cierre del ticket"
    )


class AutoCloseRequest(BaseModel):
    inactivity_minutes: int = Field(
        60,
        ge=1,
        description="Umbral en minutos sin actividad del usuario para auto-cerrar",
    )


class AutoCloseResponse(BaseModel):
    closed: list[str]


class EscalateTicketRequest(BaseModel):
    reason: EscalationReason = Field(
        EscalationReason.MANUAL,
        description="Motivo de la elevación del ticket a L2",
    )


class EscalateByCustomerRequest(BaseModel):
    reason: EscalationReason = Field(
        EscalationReason.USER_REQUESTED,
        description="Motivo de la elevación del ticket a L2",
    )
    channel: str | None = Field(
        None,
        max_length=32,
        description="Canal de origen, usado solo si hay que crear el ticket",
    )
    message: str | None = Field(
        None,
        max_length=4000,
        description=(
            "Mensaje del usuario que disparó la elevación. "
            "Si se provee, se persiste en el historial antes de extraer el resumen."
        ),
    )
