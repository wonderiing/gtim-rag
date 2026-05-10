from pydantic import BaseModel, Field

from app.schemas.query import RetrievedChunk


class ChatRequest(BaseModel):
    ticket_id: str = Field(..., min_length=1, description="Identificador del ticket")
    customer_id: str | None = Field(None, description="Identificador del cliente")
    channel: str | None = Field(None, description="Canal de origen: whatsapp, web, email…")
    question: str = Field(..., min_length=1, description="Mensaje del usuario")
    top_k: int = Field(3, ge=1, le=20, description="Número de chunks a recuperar")


class ChatResponse(BaseModel):
    ticket_id: str
    question: str
    answer: str
    chunks: list[RetrievedChunk]
