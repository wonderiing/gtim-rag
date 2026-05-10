import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_api_key
from app.infra.database import get_db
from app.schemas.chat import ChatRequest, ChatResponse
from app.schemas.query import RetrievedChunk
from app.services import chat as chat_service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/chat",
    tags=["Chat"],
    dependencies=[Depends(require_api_key)],
)


@router.post("", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    try:
        answer, results = await chat_service.chat(
            db=db,
            ticket_id=payload.ticket_id,
            question=payload.question,
            customer_id=payload.customer_id,
            channel=payload.channel,
            top_k=payload.top_k,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error en el chat: {e}",
        ) from e

    chunks = [
        RetrievedChunk(content=doc.page_content, score=float(score), metadata=doc.metadata)
        for doc, score in results
    ]
    return ChatResponse(
        ticket_id=payload.ticket_id,
        question=payload.question,
        answer=answer,
        chunks=chunks,
    )


@router.post("/stream")
async def chat_stream(
    payload: ChatRequest,
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    async def generator():
        try:
            async for delta in chat_service.chat_stream(
                db=db,
                ticket_id=payload.ticket_id,
                question=payload.question,
                customer_id=payload.customer_id,
                channel=payload.channel,
                top_k=payload.top_k,
            ):
                yield delta
        except Exception:
            logger.exception("Error durante el streaming del chat")
            yield "\n[Error generando la respuesta]"

    return StreamingResponse(
        generator(),
        media_type="text/plain; charset=utf-8",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )
