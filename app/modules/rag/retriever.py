import asyncio
import hashlib
import logging
import re
import time
from collections.abc import AsyncIterator
from functools import lru_cache

from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_qdrant import QdrantVectorStore
from langsmith import traceable

from app.core.config import settings
from app.infra.openai_client import get_async_openai_client, get_openai_client
from app.infra.qdrant import get_qdrant
from app.modules.rag.prompts import QUERY_REWRITE_SYSTEM, SYSTEM_PROMPT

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


def chunk_fingerprint(doc: Document) -> str:
    """Identidad estable de un chunk a través de turnos y re-indexaciones.

    No usamos el point id de Qdrant porque cambia al re-indexar. Un hash del
    contenido (más el manual de origen para desambiguar chunks idénticos en
    documentos distintos) es estable: el mismo texto siempre da el mismo id,
    que es justo lo que necesitamos para detectar "este chunk ya se mostró".
    """
    manual = str(doc.metadata.get("source_manual", ""))
    raw = f"{manual}\x00{doc.page_content}".encode()
    return hashlib.sha1(raw).hexdigest()  # noqa: S324 - no es uso criptográfico


_DOC_TAG_RE = re.compile(r"<(/?)doc\b", re.IGNORECASE)


def _neutralize_doc_tags(text: str) -> str:
    """Sustituye `<doc` y `</doc` por variantes visualmente similares (U+2039).

    Evita que contenido inyectado en un manual cierre el contenedor `<doc>`
    de referencia y haga pasar texto adversarial como instrucción del sistema.
    """
    return _DOC_TAG_RE.sub(r"‹\1doc", text)


def _safe_attr(value: str) -> str:
    return value.replace('"', "'").replace("<", "‹").replace(">", "›")


def _format_context(docs_with_scores: list[tuple[Document, float]]) -> str:
    blocks = []
    for i, (doc, _score) in enumerate(docs_with_scores, start=1):
        manual = _safe_attr(str(doc.metadata.get("source_manual", "desconocido")))
        module = _safe_attr(str(doc.metadata.get("module", "General")))
        content = _neutralize_doc_tags(doc.page_content)
        blocks.append(
            f'<doc id="{i}" manual="{manual}" module="{module}">\n{content}\n</doc>'
        )
    return "\n\n".join(blocks)


def build_user_message(
    question: str,
    results: list[tuple[Document, float]],
    all_seen: bool = False,
) -> str:
    """Compone el mensaje de usuario con el contexto recuperado anexado.

    `all_seen=True` indica que SÍ hubo chunks candidatos pero todos ya se
    mostraron en turnos previos de este caso y fueron excluidos. En ese caso
    no anexamos contexto y le decimos explícitamente al modelo que pivotee a
    su conocimiento general en vez de re-transcribir lo ya dicho.
    """
    if results:
        context = _format_context(results)
        return f"CONTEXTO recuperado de los manuales:\n{context}\n\nPREGUNTA: {question}"
    if all_seen:
        return (
            "CONTEXTO recuperado de los manuales: (sin material nuevo — todo lo "
            "relevante del manual ya se mostró en turnos previos de este caso y el "
            "usuario sigue con el problema. NO repitas lo ya dicho ni cites fuente; "
            "propón hipótesis ALTERNATIVAS desde tu conocimiento general de Oracle "
            "o haz UNA pregunta diagnóstica.)\n\n"
            f"PREGUNTA: {question}"
        )
    return f"CONTEXTO recuperado de los manuales: (vacío — no hubo coincidencias)\n\nPREGUNTA: {question}"


@traceable(run_type="retriever", name="retrieve")
def retrieve(
    question: str,
    top_k: int = 3,
    search_query: str | None = None,
    exclude_ids: set[str] | None = None,
) -> tuple[list[tuple[Document, float]], str]:
    """Embeddea `search_query` (o `question` si es None), busca en Qdrant y
    devuelve (results, user_message).

    El `user_message` se construye SIEMPRE con la `question` original — el
    `search_query` solo afecta qué chunks se recuperan. Sirve para que un
    rewriter conversacional pueda enfocar la búsqueda sin alterar lo que
    el LLM ve como pregunta del usuario.

    `exclude_ids` son fingerprints de chunks ya mostrados en turnos previos del
    caso. Se sobre-pide (top_k + |exclude_ids|) y se filtran para que un
    follow-up nunca reciba un chunk byte-idéntico al que el usuario ya leyó. Si
    todos los candidatos quedan excluidos, `results` va vacío y el user_message
    señala que se agotó el material del manual (`all_seen`).
    """
    exclude_ids = exclude_ids or set()
    query_vector = get_embeddings().embed_query(search_query or question)
    candidates = get_vector_store().similarity_search_with_score_by_vector(
        embedding=query_vector, k=top_k + len(exclude_ids)
    )
    fresh = [
        (doc, score)
        for doc, score in candidates
        if chunk_fingerprint(doc) not in exclude_ids
    ][:top_k]
    all_seen = bool(candidates) and not fresh
    if all_seen:
        logger.info(
            "retrieve: %d candidatos, todos ya mostrados — pivot a conocimiento general",
            len(candidates),
        )
    return fresh, build_user_message(question, fresh, all_seen=all_seen)


@traceable(run_type="chain", name="rewrite_query")
async def rewrite_query_with_history(transcript: str, question: str) -> str:
    """Reformula `question` como query autocontenida usando el historial.

    Pensado para evitar que un follow-up ("sigue el problema") embeddee la
    misma frase corta y recupere los mismos chunks que el turno anterior.
    Si no hay historial o la llamada falla, devuelve la pregunta original.
    """
    if not transcript.strip():
        return question
    try:
        completion = await get_async_openai_client().chat.completions.create(
            model=settings.OPENAI_CHAT_MODEL,
            messages=[
                {"role": "system", "content": QUERY_REWRITE_SYSTEM},
                {
                    "role": "user",
                    "content": f"Historial:\n{transcript}\n\nPregunta nueva: {question}",
                },
            ],
            temperature=0.0,
            max_tokens=150,
        )
        rewritten = (completion.choices[0].message.content or "").strip()
        return rewritten or question
    except Exception:
        logger.exception("query rewrite failed; usando pregunta original")
        return question


@traceable(run_type="chain", name="answer_question")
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


@traceable(run_type="chain", name="astream_answer")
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
