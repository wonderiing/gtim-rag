import csv

from langchain_core.documents import Document

from app.modules.rag.chunking.base import BaseChunker


class CsvChunker(BaseChunker):

    def __init__(self, rows_per_chunk: int = 1) -> None:
        self._rows_per_chunk = rows_per_chunk

    def chunk(self, path: str, doc_metadata: dict) -> list[Document]:
        base_meta = {**doc_metadata, "doc_type": "csv", "source": path, "chunk_type": "row"}

        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = [row for row in reader if any(v.strip() for v in row.values())]

        if not rows:
            return []

        chunks: list[Document] = []

        for i in range(0, len(rows), self._rows_per_chunk):
            batch = rows[i : i + self._rows_per_chunk]
            content = "\n\n".join(self._row_to_text(row) for row in batch)
            meta = {**base_meta, "row_start": i + 1, "row_end": i + len(batch)}
            chunks.append(Document(page_content=content, metadata=meta))

        return chunks

    @staticmethod
    def _row_to_text(row: dict) -> str:
        return "\n".join(f"{col}: {val}" for col, val in row.items() if val.strip())
