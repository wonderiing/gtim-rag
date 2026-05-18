from pydantic import BaseModel, Field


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
