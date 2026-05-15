from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class CloseReason(str, Enum):
    USER_CONFIRMED = "user_confirmed"
    TIMEOUT = "timeout"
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
