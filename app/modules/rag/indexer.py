from langchain_openai import OpenAIEmbeddings
from langchain_qdrant import QdrantVectorStore
from qdrant_client.models import Distance, VectorParams

from app.core.config import settings
from app.infra.qdrant import get_qdrant
from app.modules.rag.chunking import get_chunker

_VECTOR_SIZE = 1536  # text-embedding-3-small output dimensions


def _ensure_collection(collection_name: str) -> None:
    client = get_qdrant()
    existing = {c.name for c in client.get_collections().collections}
    if collection_name not in existing:
        client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=_VECTOR_SIZE, distance=Distance.COSINE),
        )


def index_document(path: str, doc_metadata: dict, doc_type: str = "oracle_support") -> int:
    """
    Selecciona el chunker adecuado según la extensión del archivo,
    lo chunkea y sube los vectores a Qdrant.
    Retorna el número de chunks indexados.
    """
    _ensure_collection(settings.QDRANT_COLLECTION)

    chunker = get_chunker(path, doc_type=doc_type)
    chunks = chunker.chunk(path, doc_metadata)
    if not chunks:
        return 0

    embeddings = OpenAIEmbeddings(
        model=settings.OPENAI_EMBEDDING_MODEL,
        openai_api_key=settings.OPENAI_API_KEY,
    )

    vector_store = QdrantVectorStore(
        client=get_qdrant(),
        collection_name=settings.QDRANT_COLLECTION,
        embedding=embeddings,
    )
    vector_store.add_documents(chunks)

    return len(chunks)
