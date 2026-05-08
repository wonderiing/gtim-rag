from enum import Enum

from pydantic import BaseModel


class DocType(str, Enum):
    oracle_support = "oracle_support"
    manual = "manual"
    faq = "faq"


class IngestResponse(BaseModel):
    filename: str
    doc_type: DocType
    manual: str
    module: str
    chunks_indexed: int
