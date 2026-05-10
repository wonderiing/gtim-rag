import asyncio
import logging
from collections.abc import AsyncIterator

from langchain_core.documents import Document
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import ChatMessage
from app.services import history
from app.services.retriever import (
    SYSTEM_PROMPT,
    build_user_message,
    get_async_openai_client,
    retrieve,
)

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20


def _build_messages(
    past: list[ChatMessage], current_user_message: str
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in past:
        messages.append({"role": msg.role, "content": msg.content})
    messages.append({"role": "user", "content": current_user_message})
    return messages


async def _prepare_turn(
    db: AsyncSession,
    ticket_id: str,
    question: str,
    customer_id: str | None,
    channel: str | None,
    top_k: int,
) -> tuple[list[tuple[Document, float]], list[dict[str, str]]]:
    await history.ensure_ticket(db, ticket_id, customer_id, channel)
    results, user_message = await asyncio.to_thread(retrieve, question, top_k)
    past = await history.load_messages(db, ticket_id, limit=HISTORY_LIMIT)
    messages = _build_messages(past, user_message)
    return results, messages


async def chat(
    db: AsyncSession,
    ticket_id: str,
    question: str,
    customer_id: str | None = None,
    channel: str | None = None,
    top_k: int = 3,
) -> tuple[str, list[tuple[Document, float]]]:
    results, messages = await _prepare_turn(
        db, ticket_id, question, customer_id, channel, top_k
    )

    completion = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=messages,
        temperature=0.2,
        max_tokens=800,
    )
    answer = completion.choices[0].message.content or ""

    await history.append_messages(
        db, ticket_id, [("user", question), ("assistant", answer)]
    )
    logger.info(
        "chat ticket=%s history=%d hits=%d", ticket_id, len(messages) - 2, len(results)
    )
    return answer, results


async def chat_stream(
    db: AsyncSession,
    ticket_id: str,
    question: str,
    customer_id: str | None = None,
    channel: str | None = None,
    top_k: int = 3,
) -> AsyncIterator[str]:
    """Streaming de la respuesta. Persiste el turno completo al cierre del stream."""
    _results, messages = await _prepare_turn(
        db, ticket_id, question, customer_id, channel, top_k
    )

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
        db, ticket_id, [("user", question), ("assistant", answer)]
    )
