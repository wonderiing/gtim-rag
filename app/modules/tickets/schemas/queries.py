from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from app.modules.tickets.schemas.common import TicketResponse


class TicketStatus(str, Enum):
    OPEN = "open"
    ESCALATED = "escalated"
    CLOSED = "closed"


class TicketDateField(str, Enum):
    CREATED_AT = "created_at"
    CLOSED_AT = "closed_at"
    ESCALATED_AT = "escalated_at"
    LAST_USER_ACTIVITY_AT = "last_user_activity_at"


class TicketListOrder(str, Enum):
    ASC = "asc"
    DESC = "desc"


class TicketListResponse(BaseModel):
    items: list[TicketResponse]
    total: int
    limit: int
    offset: int


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    meta: dict | None
    created_at: datetime


class TicketFullResponse(BaseModel):
    ticket: TicketResponse
    messages: list[ChatMessageResponse]
