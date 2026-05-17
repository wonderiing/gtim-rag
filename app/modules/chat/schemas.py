from pydantic import BaseModel, Field

from app.modules.rag.schemas import RetrievedChunk


class ChatRequest(BaseModel):
    customer_id: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Identidad estable del cliente (p. ej. wa_id de WhatsApp)",
    )
    channel: str | None = Field(
        None, max_length=32, description="Canal de origen: whatsapp, web, email…"
    )
    question: str = Field(
        ..., min_length=1, max_length=4000, description="Mensaje del usuario"
    )
    top_k: int = Field(3, ge=1, le=20, description="Número de chunks a recuperar")


class ChatResponse(BaseModel):
    ticket_id: str
    question: str
    answer: str
    chunks: list[RetrievedChunk]
    should_request_feedback: bool = False
