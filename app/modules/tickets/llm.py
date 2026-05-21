"""Wrappers sobre OpenAI usados por el módulo de tickets.

Aislados del resto de `service.py` para que la lógica de ciclo de vida del
ticket (DB) quede sin dependencias del LLM y pueda testearse sin mockear OpenAI.
"""
import asyncio
import json
import logging
import re
import unicodedata

from langsmith import traceable

from app.core.config import settings
from app.infra.openai_client import get_async_openai_client
from app.modules.chat.model import ChatMessage
from app.modules.tickets.prompts import (
    ESCALATION_INTENT_SYSTEM,
    EXTRACTION_SYSTEM,
    RESOLUTION_INTENT_SYSTEM,
)

logger = logging.getLogger(__name__)


def _normalize(text: str) -> str:
    """Pasa a minúsculas y quita acentos. Hace que el pre-filtro acepte
    variantes como "quedó" / "quedo" o "resolvió" / "resolvio" con la
    misma lista de keywords."""
    text = text.lower()
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


# Tokens que justifican gastar un LLM para CLASIFICAR INTENCIÓN DE CIERRE/ESCALADO.
# Si ninguno aparece, el mensaje es casi con certeza una pregunta normal y
# devolvemos resolved=False sin llamar al LLM.
# Conservador: ante la duda incluir, pagar una llamada de más es mejor que
# perder un cierre legítimo.
_RESOLUTION_TRIGGER_RE = re.compile(
    r"\b("
    r"listo|perfecto|gracias|quedo|resuelto|resolvio|funciona|funciono|funca|"
    r"jalo|jala|jalando|solucionado|genial|correcto|ya esta|ya estamos|"
    r"sirve|sirvio|arreglo|arreglado|arreglada|salio|"
    r"ok|okay|vale|chido"
    r")\b"
)

# Patrones de cierre INEQUÍVOCOS. Si el mensaje completo (tras normalizar y
# limpiar puntuación) coincide con alguno, devolvemos resolved=True sin gastar
# una llamada al LLM. La varianza del clasificador a temperatura 0.2 ha cerrado
# falsos negativos con frases tan claras como "listo funciono" — esto las saca
# del camino del LLM.
_RESOLUTION_DIRECT_CONFIRM_RE = re.compile(
    r"^("
    r"listo|perfecto|solucionado|resuelto|resolvio|"
    r"funciono|funciona|jalo|jala|sirvio|arreglado|arreglo|salio|"
    r"ya quedo|ya esta|ya esta listo|ya quedo listo|"
    r"ya funciono|ya funciona|ya jalo|ya sirvio|ya arreglo|"
    r"listo gracias|gracias listo|perfecto gracias|gracias perfecto|"
    r"listo funciono|listo funciona|listo ya quedo|perfecto funciono|"
    r"ya funciono gracias|ya quedo gracias|ya jalo gracias|"
    r"sirvio gracias|jalo gracias|todo listo|todo bien|todo bien gracias"
    r")$"
)

_PUNCT_RE = re.compile(r"[^\w\s]")

_ESCALATION_TRIGGER_RE = re.compile(
    r"\b("
    r"humano|humana|agente|asesor|persona|personas|bot|soporte"
    r"|elev\w*|escal\w*|transfier\w*|transfer\w*"
    r")\b"
)


def _has_any_trigger(message: str, pattern: re.Pattern[str]) -> bool:
    return pattern.search(_normalize(message)) is not None


def _is_direct_resolution_confirmation(message: str) -> bool:
    cleaned = _PUNCT_RE.sub(" ", _normalize(message))
    cleaned = " ".join(cleaned.split())
    return bool(_RESOLUTION_DIRECT_CONFIRM_RE.fullmatch(cleaned))


def _format_transcript(history: list[ChatMessage]) -> str:

    lines = []
    for m in history:
        content = m.content.replace("\r", " ").replace("\n", " ")
        lines.append(f"{m.role.upper()}: {content}")
    return "\n".join(lines)


@traceable(run_type="chain", name="extract_error_solution")
async def extract_error_solution(history: list[ChatMessage]) -> tuple[str, str]:

    if not history:
        return "", ""

    transcript = _format_transcript(history)
    completion = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=[
            {"role": "system", "content": EXTRACTION_SYSTEM},
            {"role": "user", "content": f"Historial:\n{transcript}"},
        ],
        temperature=0.5,
        max_tokens=800,
        response_format={"type": "json_object"},
    )

    raw = completion.choices[0].message.content or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Extracción de error/solución no devolvió JSON parseable: %r", raw)
        return "", ""

    error = str(data.get("error") or "").strip()
    solucion = str(data.get("solucion") or "").strip()
    return error, solucion


async def _classify_json_intent(
    message: str, system_prompt: str, flag_key: str
) -> tuple[bool, str]:

    completion = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": message},
        ],
        temperature=0.2,
        max_tokens=120,
        response_format={"type": "json_object"},
    )

    raw = completion.choices[0].message.content or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(
            "Clasificación '%s' no devolvió JSON parseable: %r", flag_key, raw
        )
        return False, "parse_error"

    flag = bool(data.get(flag_key, False))
    reason = str(data.get("reason") or "").strip()
    return flag, reason


@traceable(run_type="chain", name="classify_resolution_intent")
async def classify_resolution_intent(message: str) -> tuple[bool, str]:
    if _is_direct_resolution_confirmation(message):
        logger.debug("classify_resolution_intent: direct confirmation (skip LLM)")
        return True, "direct_confirmation"
    if not _has_any_trigger(message, _RESOLUTION_TRIGGER_RE):
        logger.debug("classify_resolution_intent: skip LLM (no trigger keywords)")
        return False, "no_trigger_keywords"
    return await _classify_json_intent(message, RESOLUTION_INTENT_SYSTEM, "resolved")


@traceable(run_type="chain", name="classify_escalation_intent")
async def classify_escalation_intent(message: str) -> tuple[bool, str]:
    if not _has_any_trigger(message, _ESCALATION_TRIGGER_RE):
        logger.debug("classify_escalation_intent: skip LLM (no trigger keywords)")
        return False, "no_trigger_keywords"
    return await _classify_json_intent(message, ESCALATION_INTENT_SYSTEM, "escalate")


@traceable(run_type="chain", name="classify_intent")
async def classify_intent(message: str) -> tuple[tuple[bool, str], tuple[bool, str]]:
    """Clasifica resolución y elevación en paralelo. Devuelve ((resolved, reason), (escalate, reason)).

    Cada clasificador conserva su propio pre-filtro de keywords, por lo que un
    mensaje sin triggers cuesta dos regex y cero llamadas al LLM."""
    resolution, escalation = await asyncio.gather(
        classify_resolution_intent(message),
        classify_escalation_intent(message),
    )
    return resolution, escalation
