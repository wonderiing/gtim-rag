from pathlib import Path

from app.modules.rag.chunking.base import BaseChunker
from app.modules.rag.chunking.csv_chunker import CsvChunker
from app.modules.rag.chunking.pdf_chunker import PdfChunker

SUPPORTED_EXTENSIONS = {".pdf", ".csv"}


def get_chunker(path: str, doc_type: str = "oracle_support") -> BaseChunker:
    """
    Retorna el chunker adecuado según la extensión del archivo.

    Args:
        path:     Ruta al archivo a procesar.
        doc_type: Solo aplica a PDFs — controla chunk_size/overlap.
                  Ignorado para otros formatos.

    Raises:
        ValueError: Si la extensión no tiene un chunker registrado.
    """
    ext = Path(path).suffix.lower()

    if ext == ".pdf":
        return PdfChunker(doc_type=doc_type)
    if ext == ".csv":
        return CsvChunker()

    raise ValueError(
        f"No hay chunker registrado para archivos '{ext}'. "
        f"Formatos soportados: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
    )
