import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status

from app.api.deps import require_api_key
from app.chunking.factory import SUPPORTED_EXTENSIONS
from app.schemas.documents import DocType, IngestResponse
from app.services.indexer import index_document

# Requieere de API KEY
router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
    dependencies=[Depends(require_api_key)],
)


@router.post("/ingest", response_model=IngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_document(
    file: UploadFile,
    manual: str = Form(..., description="Nombre del manual o fuente"),
    module: str = Form("General", description="Módulo del sistema (ej. Integration, GL, EPM)"),
    doc_type: DocType = Form(DocType.oracle_support, description="Tipo de documento (solo aplica a PDFs)"),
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
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)) from e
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
