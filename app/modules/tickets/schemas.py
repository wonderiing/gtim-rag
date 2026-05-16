from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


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


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    customer_id: str | None
    channel: str | None
    status: str
    error_summary: str | None
    resolution_summary: str | None
    resolved_by: str | None
    created_at: datetime
    closed_at: datetime | None
    last_user_activity_at: datetime | None
    escalated_at: datetime | None
    escalation_reason: str | None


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


class IntentCheckRequest(BaseModel):
    message: str = Field(
        ..., min_length=1, max_length=1000, description="Mensaje del usuario a clasificar"
    )


class IntentCheckResponse(BaseModel):
    resolved: bool
    reason: str


class EscalationCheckRequest(BaseModel):
    message: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Mensaje del usuario a clasificar para intención de elevación",
    )


class EscalationCheckResponse(BaseModel):
    escalate: bool
    reason: str


class IntentClassifyRequest(BaseModel):
    message: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Mensaje del usuario a clasificar para intención de cierre y elevación",
    )


class IntentClassifyResponse(BaseModel):
    resolved: bool
    escalate: bool
    resolution_reason: str
    escalation_reason: str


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
