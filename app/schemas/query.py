from pydantic import BaseModel, Field


class RetrievedChunk(BaseModel):
    content: str
    score: float
    metadata: dict


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Pregunta del usuario")
    top_k: int = Field(3, ge=1, le=20, description="Número de chunks a recuperar")


class QueryResponse(BaseModel):
    question: str
    answer: str
    chunks: list[RetrievedChunk]


class AnswerResponse(BaseModel):
    answer: str
