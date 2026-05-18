from datetime import datetime

from pydantic import BaseModel, ConfigDict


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
