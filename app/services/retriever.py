import asyncio
import logging
import time
from collections.abc import AsyncIterator
from functools import lru_cache

from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_qdrant import QdrantVectorStore
from openai import AsyncOpenAI, OpenAI

from app.config import settings
from app.infra.qdrant import get_qdrant

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_embeddings() -> OpenAIEmbeddings:
    return OpenAIEmbeddings(
        model=settings.OPENAI_EMBEDDING_MODEL,
        openai_api_key=settings.OPENAI_API_KEY,
    )


@lru_cache(maxsize=1)
def get_vector_store() -> QdrantVectorStore:
    return QdrantVectorStore(
        client=get_qdrant(),
        collection_name=settings.QDRANT_COLLECTION,
        embedding=get_embeddings(),
    )


@lru_cache(maxsize=1)
def get_openai_client() -> OpenAI:
    return OpenAI(api_key=settings.OPENAI_API_KEY)


@lru_cache(maxsize=1)
def get_async_openai_client() -> AsyncOpenAI:
    return AsyncOpenAI(api_key=settings.OPENAI_API_KEY)

SYSTEM_PROMPT = """Eres un asistente de soporte técnico de Grupo TI especializado en sistemas Oracle (GL, EPM, Integration, etc.).

Reglas de respuesta, en orden de prioridad:

1. Si el CONTEXTO proporcionado contiene la información necesaria para responder, básate exclusivamente en él y cita al final el manual y módulo correspondientes en el formato: "Fuente: <manual> — módulo <módulo>". Si varios fragmentos aplican, cítalos todos.

2. Si la respuesta se encuentra en el contexto, pero crees que es ambigua entonces utilizala y complementala con tu conocimiento general.

3. Si el CONTEXTO no incluye la respuesta con tu conocimiento general como cualquier asistente. 

4. Si la pregunta es ambigua, pide la aclaración mínima necesaria antes de responder.


Estilo:
- Responde en español, como asistente humano.
- Estructura con pasos numerados o viñetas cuando describas un procedimiento.
- No inventes nombres de pantallas, rutas de menú, comandos ni citas a manuales que no aparezcan en el contexto.
- Sé conciso: no repitas la pregunta ni añadas relleno."""


def _format_context(docs_with_scores: list[tuple[Document, float]]) -> str:
    blocks = []
    for i, (doc, _score) in enumerate(docs_with_scores, start=1):
        manual = doc.metadata.get("source_manual", "desconocido")
        module = doc.metadata.get("module", "General")
        blocks.append(
            f"[Fragmento {i} | manual: {manual} | módulo: {module}]\n{doc.page_content}"
        )
    return "\n\n".join(blocks)


def build_user_message(question: str, results: list[tuple[Document, float]]) -> str:
    """Compone el mensaje de usuario con el contexto recuperado anexado."""
    if results:
        context = _format_context(results)
        return f"CONTEXTO recuperado de los manuales:\n{context}\n\nPREGUNTA: {question}"
    return f"CONTEXTO recuperado de los manuales: (vacío — no hubo coincidencias)\n\nPREGUNTA: {question}"


def retrieve(
    question: str, top_k: int = 3
) -> tuple[list[tuple[Document, float]], str]:
    """Embeddea la pregunta, busca en Qdrant y devuelve (results, user_message)."""
    query_vector = get_embeddings().embed_query(question)
    results = get_vector_store().similarity_search_with_score_by_vector(
        embedding=query_vector, k=top_k
    )
    return results, build_user_message(question, results)


def answer_question(question: str, top_k: int = 3) -> tuple[str, list[tuple[Document, float]]]:
    """
    Recupera los top-K chunks más cercanos a la pregunta y los usa como
    contexto para que un LLM de OpenAI genere una respuesta.

    Returns:
        (respuesta del LLM, lista de (Document, score) recuperados)
    """
    t_total = time.perf_counter()

    t0 = time.perf_counter()
    query_vector = get_embeddings().embed_query(question)
    t_embed = time.perf_counter() - t0

    t0 = time.perf_counter()
    results = get_vector_store().similarity_search_with_score_by_vector(
        embedding=query_vector, k=top_k
    )
    t_search = time.perf_counter() - t0

    user_message = build_user_message(question, results)

    t0 = time.perf_counter()
    completion = get_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        max_tokens=800,
    )
    t_chat = time.perf_counter() - t0

    answer = completion.choices[0].message.content or ""

    usage = getattr(completion, "usage", None)
    prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
    completion_tokens = getattr(usage, "completion_tokens", None) if usage else None

    logger.info(
        "answer_question timings (s): embed=%.3f search=%.3f chat=%.3f total=%.3f "
        "| top_k=%d hits=%d | prompt_tokens=%s completion_tokens=%s",
        t_embed,
        t_search,
        t_chat,
        time.perf_counter() - t_total,
        top_k,
        len(results),
        prompt_tokens,
        completion_tokens,
    )

    return answer, results


async def astream_answer(question: str, top_k: int = 3) -> AsyncIterator[str]:
    """
    Versión streaming de answer_question. Hace el embedding y la búsqueda en
    Qdrant en un threadpool (siguen siendo síncronos en langchain) y luego
    abre un stream con AsyncOpenAI, yieldeando deltas de texto a medida que
    llegan. El primer token suele estar disponible en <1s aunque la respuesta
    completa tarde varios segundos.
    """
    t_total = time.perf_counter()

    t0 = time.perf_counter()
    query_vector = await asyncio.to_thread(get_embeddings().embed_query, question)
    t_embed = time.perf_counter() - t0

    t0 = time.perf_counter()
    results = await asyncio.to_thread(
        get_vector_store().similarity_search_with_score_by_vector,
        query_vector,
        top_k,
    )
    t_search = time.perf_counter() - t0

    user_message = build_user_message(question, results)

    t0 = time.perf_counter()
    t_first_token: float | None = None
    completion_tokens = 0

    stream = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        max_tokens=800,
        stream=True,
    )

    async for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta.content
        if not delta:
            continue
        if t_first_token is None:
            t_first_token = time.perf_counter() - t0
        completion_tokens += 1
        yield delta

    t_chat = time.perf_counter() - t0

    logger.info(
        "astream_answer timings (s): embed=%.3f search=%.3f ttft=%.3f chat=%.3f total=%.3f "
        "| top_k=%d hits=%d | delta_chunks=%d",
        t_embed,
        t_search,
        t_first_token if t_first_token is not None else -1.0,
        t_chat,
        time.perf_counter() - t_total,
        top_k,
        len(results),
        completion_tokens,
    )


def warmup() -> None:
    """Calienta clientes y conexiones para evitar el cold start de la primera petición."""
    t0 = time.perf_counter()
    try:
        get_embeddings().embed_query("warmup")
        get_qdrant().get_collections()
        get_openai_client()
        get_async_openai_client()
        logger.info("retriever warmup OK in %.3fs", time.perf_counter() - t0)
    except Exception:
        logger.exception("retriever warmup failed (continuando)")
