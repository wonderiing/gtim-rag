import asyncio
import logging
from collections.abc import AsyncIterator

from langchain_core.documents import Document
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.infra.openai_client import get_async_openai_client
from app.modules.chat import history
from app.modules.chat.model import ChatMessage
from app.modules.rag.prompts import SYSTEM_PROMPT
from app.modules.rag.retriever import build_user_message, retrieve
from app.modules.tickets import service as tickets_service
from app.modules.tickets.model import Ticket

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20

ESCALATED_REPLY = (
    "Tu caso ya está asignado a un agente humano. En breve te contactará. "
    "Mientras tanto, puedes escribir aquí cualquier detalle adicional y "
    "quedará registrado en el ticket."
)


def _build_messages(
    past: list[ChatMessage], current_user_message: str
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in past:
        messages.append({"role": msg.role, "content": msg.content})
    messages.append({"role": "user", "content": current_user_message})
    return messages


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
) -> tuple[list[tuple[Document, float]], list[dict[str, str]]]:
    results, user_message = await asyncio.to_thread(retrieve, question, top_k)
    past = await history.load_messages(db, ticket_id, limit=HISTORY_LIMIT)
    messages = _build_messages(past, user_message)
    return results, messages


async def chat(
    db: AsyncSession,
    customer_id: str,
    question: str,
    channel: str | None = None,
    top_k: int = 3,
) -> tuple[str, str, list[tuple[Document, float]]]:
    """Devuelve (ticket_id, answer, results). El ticket_id es el abierto del cliente o uno nuevo.

    Si el ticket está elevado a L2, no se llama al LLM ni al RAG: se persiste el
    mensaje del usuario para que el agente humano lo vea y se devuelve una
    respuesta fija."""
    ticket = await _ensure_open_ticket(db, customer_id, channel)

    if tickets_service.is_escalated(ticket):
        await history.append_messages(
            db, ticket.id, [("user", question), ("assistant", ESCALATED_REPLY)]
        )
        logger.info("chat short-circuited (escalated) ticket=%s", ticket.id)
        return ticket.id, ESCALATED_REPLY, []

    results, messages = await _build_turn_context(db, ticket.id, question, top_k)

    completion = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=messages,
        temperature=0.2,
        max_tokens=800,
    )
    answer = completion.choices[0].message.content or ""

    await history.append_messages(
        db, ticket.id, [("user", question), ("assistant", answer)]
    )
    logger.info(
        "chat ticket=%s history=%d hits=%d", ticket.id, len(messages) - 2, len(results)
    )
    return ticket.id, answer, results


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

    _results, messages = await _build_turn_context(db, ticket.id, question, top_k)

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
        db, ticket.id, [("user", question), ("assistant", answer)]
    )
