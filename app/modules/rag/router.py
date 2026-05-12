import logging
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse

from app.core.auth import require_api_key
from app.modules.rag.chunking.factory import SUPPORTED_EXTENSIONS
from app.modules.rag.indexer import index_document
from app.modules.rag.retriever import answer_question, astream_answer
from app.modules.rag.schemas import (
    AnswerResponse,
    DocType,
    IngestResponse,
    QueryRequest,
    QueryResponse,
    RetrievedChunk,
)

logger = logging.getLogger(__name__)

query_router = APIRouter(
    prefix="/query",
    tags=["Query"],
    dependencies=[Depends(require_api_key)],
)

documents_router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
    dependencies=[Depends(require_api_key)],
)


@query_router.post("", response_model=QueryResponse)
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


@query_router.post("/answer", response_model=AnswerResponse)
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


@query_router.post("/ask")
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


@documents_router.post(
    "/ingest", response_model=IngestResponse, status_code=status.HTTP_201_CREATED
)
def ingest_document(
    file: UploadFile,
    manual: str = Form(..., description="Nombre del manual o fuente"),
    module: str = Form("General", description="Módulo del sistema (ej. Integration, GL, EPM)"),
    doc_type: DocType = Form(
        DocType.oracle_support, description="Tipo de documento (solo aplica a PDFs)"
    ),
) -> IngestResponse:
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()

    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Formato no soportado '{ext}'. Aceptados: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )

    doc_metadata = {"source_manual": manual, "module": module}

    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(file.file.read())
        tmp_path = tmp.name

    try:
        chunks_indexed = index_document(tmp_path, doc_metadata, doc_type.value)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error durante la indexación: {e}",
        ) from e
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    return IngestResponse(
        filename=filename,
        doc_type=doc_type,
        manual=manual,
        module=module,
        chunks_indexed=chunks_indexed,
    )
