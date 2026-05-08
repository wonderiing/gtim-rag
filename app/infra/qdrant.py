from qdrant_client import QdrantClient

from app.config import settings

client = QdrantClient(url=settings.QDRANT_URL)


def get_qdrant() -> QdrantClient:
    return client
