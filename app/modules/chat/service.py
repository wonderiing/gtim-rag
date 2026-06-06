import asyncio
import json
import logging
from collections.abc import AsyncIterator

from langchain_core.documents import Document
from langsmith import traceable
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.infra.openai_client import get_async_openai_client
from app.modules.chat import history
from app.modules.chat.model import ChatMessage
from app.modules.rag.prompts import SYSTEM_PROMPT, SYSTEM_PROMPT_JSON
from app.modules.rag.retriever import (
    chunk_fingerprint,
    retrieve,
    rewrite_query_with_history,
)
from app.modules.tickets import service as tickets_service
from app.modules.tickets.model import Ticket

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20
REWRITE_TRANSCRIPT_TURNS = 6

ESCALATED_REPLY = (
    "Tu caso ya está asignado a un agente humano. En breve te contactará. "
    "Mientras tanto, puedes escribir aquí cualquier detalle adicional y "
    "quedará registrado en el ticket."
)


def _build_messages(
    past: list[ChatMessage],
    current_user_message: str,
    system_prompt: str = SYSTEM_PROMPT,
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for msg in past:
        messages.append({"role": msg.role, "content": msg.content})
    messages.append({"role": "user", "content": current_user_message})
    return messages


def _format_rewrite_transcript(past: list[ChatMessage]) -> str:
    """Genera el transcript que ve el query rewriter. Solo los últimos N
    turnos, aplastando newlines internos para mantener el formato plano y
    barato en tokens."""
    recent = past[-REWRITE_TRANSCRIPT_TURNS:]
    lines = [
        f"{m.role.upper()}: {m.content.replace(chr(10), ' ').replace(chr(13), ' ')}"
        for m in recent
    ]
    return "\n".join(lines)


async def _ensure_open_ticket(
    db: AsyncSession,
    customer_id: str,
    channel: str | None,
) -> Ticket:
    ticket_id = await history.get_or_create_open_ticket(db, customer_id, channel)
    ticket = await db.get(Ticket, ticket_id)
    assert ticket is not None  # acabamos de obtenerlo/crearlo
    return ticket


async def _build_turn_context(
    db: AsyncSession,
    ticket_id: str,
    question: str,
    top_k: int,
    system_prompt: str = SYSTEM_PROMPT,
) -> tuple[list[tuple[Document, float]], list[dict[str, str]]]:
    past = await history.load_messages(db, ticket_id, limit=HISTORY_LIMIT)
    transcript = _format_rewrite_transcript(past)
    search_query = await rewrite_query_with_history(transcript, question)
    if search_query != question:
        logger.info("query rewrite: %r → %r", question, search_query)
    exclude_ids = await history.load_shown_chunk_ids(db, ticket_id)
    results, user_message = await asyncio.to_thread(
        retrieve, question, top_k, search_query, exclude_ids
    )
    messages = _build_messages(past, user_message, system_prompt=system_prompt)
    return results, messages


def _assistant_meta(results: list[tuple[Document, float]]) -> dict | None:
    """Meta para el mensaje del asistente: fingerprints de los chunks usados,
    para que turnos siguientes del caso los excluyan del retrieval."""
    if not results:
        return None
    return {"chunk_ids": [chunk_fingerprint(doc) for doc, _ in results]}


def _parse_json_answer(raw: str) -> tuple[str, bool]:
    """Parsea la respuesta JSON del LLM. Si falla, devuelve el texto crudo y feedback=False."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("chat: respuesta del LLM no es JSON válido: %r", raw[:200])
        return raw, False

    answer = data.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        logger.warning("chat: JSON sin campo 'answer' válido: %r", raw[:200])
        return raw, False

    return answer, bool(data.get("should_request_feedback", False))


@traceable(run_type="chain", name="chat")
async def chat(
    db: AsyncSession,
    customer_id: str,
    question: str,
    channel: str | None = None,
    top_k: int = 3,
) -> tuple[str, str, bool, list[tuple[Document, float]]]:
    """Devuelve (ticket_id, answer, should_request_feedback, results). El ticket_id es el abierto del cliente o uno nuevo.

    Si el ticket está elevado a L2, no se llama al LLM ni al RAG: se persiste el
    mensaje del usuario para que el agente humano lo vea y se devuelve una
    respuesta fija."""
    ticket = await _ensure_open_ticket(db, customer_id, channel)

    if tickets_service.is_escalated(ticket):
        await history.append_messages(
            db, ticket.id, [("user", question), ("assistant", ESCALATED_REPLY)]
        )
        logger.info("chat short-circuited (escalated) ticket=%s", ticket.id)
        return ticket.id, ESCALATED_REPLY, False, []

    results, messages = await _build_turn_context(
        db, ticket.id, question, top_k, system_prompt=SYSTEM_PROMPT_JSON
    )

    completion = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=messages,
        temperature=0.2,
        max_tokens=800,
        response_format={"type": "json_object"},
    )
    raw = completion.choices[0].message.content or ""
    answer, should_request_feedback = _parse_json_answer(raw)

    await history.append_messages(
        db,
        ticket.id,
        [("user", question), ("assistant", answer)],
        metas=[None, _assistant_meta(results)],
    )
    logger.info(
        "chat ticket=%s history=%d hits=%d feedback=%s",
        ticket.id,
        len(messages) - 2,
        len(results),
        should_request_feedback,
    )
    return ticket.id, answer, should_request_feedback, results


@traceable(run_type="chain", name="chat_stream")
async def chat_stream(
    db: AsyncSession,
    customer_id: str,
    question: str,
    channel: str | None = None,
    top_k: int = 3,
) -> AsyncIterator[str]:
    """Streaming de la respuesta. Persiste el turno completo al cierre del stream.

    Si el ticket está elevado a L2, emite la respuesta fija en un único chunk y
    persiste el mensaje del usuario sin llamar al LLM."""
    ticket = await _ensure_open_ticket(db, customer_id, channel)

    if tickets_service.is_escalated(ticket):
        await history.append_messages(
            db, ticket.id, [("user", question), ("assistant", ESCALATED_REPLY)]
        )
        logger.info("chat_stream short-circuited (escalated) ticket=%s", ticket.id)
        yield ESCALATED_REPLY
        return

    results, messages = await _build_turn_context(db, ticket.id, question, top_k)

    stream = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=messages,
        temperature=0.2,
        max_tokens=800,
        stream=True,
    )

    chunks: list[str] = []
    async for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta.content
        if not delta:
            continue
        chunks.append(delta)
        yield delta

    answer = "".join(chunks)
    await history.append_messages(
        db,
        ticket.id,
        [("user", question), ("assistant", answer)],
        metas=[None, _assistant_meta(results)],
    )
