from abc import ABC, abstractmethod

from langchain_core.documents import Document


class BaseChunker(ABC):
    """
    Estrategia de chunking para un tipo de documento.
    Cada subclase encapsula la lógica de extracción y división
    para un formato específico (PDF, CSV, etc.).
    """

    @abstractmethod
    def chunk(self, path: str, doc_metadata: dict) -> list[Document]:
        """
        Procesa el archivo en `path` y retorna la lista de Documents
        listos para vectorizar, con `doc_metadata` enriqueciendo cada chunk.
        """
