import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.api.deps import require_api_key
from app.schemas.query import AnswerResponse, QueryRequest, QueryResponse, RetrievedChunk
from app.services.retriever import answer_question, astream_answer

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/query",
    tags=["Query"],
    dependencies=[Depends(require_api_key)],
)


@router.post("", response_model=QueryResponse)
def query(payload: QueryRequest) -> QueryResponse:
    try:
        answer, results = answer_question(payload.question, top_k=payload.top_k)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al responder la pregunta: {e}",
        ) from e

    chunks = [
        RetrievedChunk(content=doc.page_content, score=float(score), metadata=doc.metadata)
        for doc, score in results
    ]
    return QueryResponse(question=payload.question, answer=answer, chunks=chunks)


@router.post("/answer", response_model=AnswerResponse)
def answer(payload: QueryRequest) -> AnswerResponse:
    """Endpoint sync que devuelve solo el answer en JSON. Pensado para n8n / WhatsApp."""
    try:
        answer, _ = answer_question(payload.question, top_k=payload.top_k)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al responder la pregunta: {e}",
        ) from e

    return AnswerResponse(answer=answer)


@router.post("/ask")
async def ask(payload: QueryRequest) -> StreamingResponse:
    async def generator():
        try:
            async for delta in astream_answer(payload.question, top_k=payload.top_k):
                yield delta
        except Exception:
            logger.exception("Error durante el streaming de la respuesta")
            yield "\n[Error generando la respuesta]"

    return StreamingResponse(
        generator(),
        media_type="text/plain; charset=utf-8",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )
