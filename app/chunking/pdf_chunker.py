import re

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.chunking.base import BaseChunker

_CHUNK_SETTINGS: dict[str, dict] = {
    "oracle_support": {"chunk_size": 1500, "chunk_overlap": 150},
    "manual":         {"chunk_size": 1500, "chunk_overlap": 150},
    "faq":            {"chunk_size": 600,  "chunk_overlap":  80},
}

_HEADERS_TO_SPLIT = [
    ("#",  "section"),
    ("##", "subsection"),
]

_TABLE_RE = re.compile(
    r'(\|.+\|[ \t]*[\n\r]'
    r'\|[-: |]+\|[ \t]*[\n\r]'
    r'(?:\|.+\|[ \t]*[\n\r]?)+)'
)

_PIC_STUB_RE = re.compile(
    r'^[ \t]*\*{0,2}=*>\s*picture\s*\[[^\]]*\]\s*intentionally\s+omitted\s*<=*\*{0,2}[ \t]*$',
    re.IGNORECASE | re.MULTILINE,
)

_SCENARIO_RE = re.compile(
    r'^(?:#{1,6}[ \t]+)?\*{0,2}\s*(ESCENARIO\s+\d+\s*[:\-]\s*[^\n*]+?)\s*\*{0,2}[ \t]*$',
    re.IGNORECASE | re.MULTILINE,
)

_SUBHEAD_RE = re.compile(
    r'^##[ \t]+(Impacto|Resoluci[oó]n(?:[ \t]+y[ \t]+ruta)?)[ \t]*$',
    re.IGNORECASE | re.MULTILINE,
)

_BLANK_RUN_RE = re.compile(r'\n{3,}')
_PLACEHOLDER_RE = re.compile(r'\[\[TABLE_(\d+)\]\]')

_MIN_BODY_CHARS = 80


def _normalize_markdown(md: str) -> str:
    md = _PIC_STUB_RE.sub('', md)
    md = _SCENARIO_RE.sub(lambda m: f'## {m.group(1).strip()}', md)
    md = _SUBHEAD_RE.sub(lambda m: f'### {m.group(1)}', md)
    md = _BLANK_RUN_RE.sub('\n\n', md)
    return md.strip()


def _mask_tables(md: str) -> tuple[str, list[str]]:
    tables: list[str] = []

    def _swap(match: re.Match) -> str:
        tables.append(match.group(0))
        return f'\n\n[[TABLE_{len(tables) - 1}]]\n\n'

    return _TABLE_RE.sub(_swap, md), tables


def _body_length(content: str) -> int:
    """Length of `content` excluding header lines — used to drop header-only chunks."""
    body = [ln for ln in content.splitlines() if not ln.lstrip().startswith('#')]
    return len(' '.join(body).strip())


class PdfChunker(BaseChunker):

    def __init__(self, doc_type: str = "oracle_support") -> None:
        self._settings = _CHUNK_SETTINGS.get(doc_type, _CHUNK_SETTINGS["oracle_support"])
        self._doc_type = doc_type

    def chunk(self, path: str, doc_metadata: dict) -> list[Document]:
        base_meta = {**doc_metadata, "doc_type": self._doc_type, "source": path}

        raw_md = self._extract_markdown(path)
        normalized = _normalize_markdown(raw_md)
        masked, tables = _mask_tables(normalized)

        header_splitter = MarkdownHeaderTextSplitter(
            headers_to_split_on=_HEADERS_TO_SPLIT,
            strip_headers=False,
        )
        sections = header_splitter.split_text(masked)

        chunk_size = self._settings["chunk_size"]
        secondary = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=self._settings["chunk_overlap"],
            separators=["\n\n\n", "\n\n", "\n", ". ", " "],
        )

        text_chunks: list[Document] = []
        for section in sections:
            if len(section.page_content) <= chunk_size:
                text_chunks.append(section)
                continue

            sub_docs = secondary.split_documents([section])
            header_prefix = self._build_header_prefix(section.metadata)
            for sd in sub_docs:
                first_line = sd.page_content.lstrip().split('\n', 1)[0]
                if header_prefix and not first_line.startswith('#'):
                    sd.page_content = f'{header_prefix}{sd.page_content}'
            text_chunks.extend(sub_docs)

        final_chunks: list[Document] = []
        for ch in text_chunks:
            ch.metadata = {**base_meta, **ch.metadata}
            table_ids = _PLACEHOLDER_RE.findall(ch.page_content)

            if table_ids:
                text_only = _PLACEHOLDER_RE.sub('', ch.page_content)
                text_only = _BLANK_RUN_RE.sub('\n\n', text_only).strip()
                if _body_length(text_only) >= _MIN_BODY_CHARS:
                    ch.page_content = text_only
                    final_chunks.append(ch)
                table_meta = {**ch.metadata, "chunk_type": "table"}
                for tid in table_ids:
                    final_chunks.extend(self._table_to_chunks(tables[int(tid)], table_meta))
            elif _body_length(ch.page_content) >= _MIN_BODY_CHARS:
                final_chunks.append(ch)

        return final_chunks

    @staticmethod
    def _extract_markdown(path: str) -> str:
        import pymupdf4llm
        return pymupdf4llm.to_markdown(path)

    @staticmethod
    def _build_header_prefix(metadata: dict) -> str:
        parts: list[str] = []
        if value := metadata.get("section"):
            parts.append(f'# {value}')
        if value := metadata.get("subsection"):
            parts.append(f'## {value}')
        return ('\n'.join(parts) + '\n\n') if parts else ''

    @staticmethod
    def _table_to_chunks(table: str, meta: dict) -> list[Document]:
        rows = table.strip().splitlines()
        if len(rows) < 3:
            return []

        header_row, separator_row, data_rows = rows[0], rows[1], rows[2:]
        if len(table) <= 1400:
            return [Document(page_content=table, metadata=meta)]

        batch = 20
        return [
            Document(
                page_content="\n".join([header_row, separator_row] + data_rows[i : i + batch]),
                metadata=meta,
            )
            for i in range(0, len(data_rows), batch)
        ]
