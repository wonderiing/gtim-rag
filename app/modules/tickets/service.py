import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.infra.openai_client import get_async_openai_client
from app.modules.chat.model import ChatMessage
from app.modules.tickets.model import Ticket

logger = logging.getLogger(__name__)

STATUS_OPEN = "open"
STATUS_CLOSED = "closed"

EXTRACTION_SYSTEM = """Eres un analista de soporte técnico que documenta tickets para una base de conocimiento (RAG). A partir del historial de conversación entre un usuario y el asistente, devuelves UN único JSON con dos campos:

{
  "error": "descripción breve y específica del problema reportado por el usuario",
  "solucion": "procedimiento concreto que resolvió o atendió el problema, redactado como artículo de base de conocimiento"
}

Reglas para `error`:
- Describe el síntoma o problema tal como lo planteó el usuario, mencionando módulo, pantalla, acción o mensaje de error específico si aparece.
- No incluyas la solución ni hipótesis.

Reglas para `solucion` (CRÍTICAS, esto alimenta un RAG):
- Redacta en estilo procedimental e imperativo ("Abre…", "Selecciona…", "Configura…"), no en estilo narrativo en pasado ("Se le indicó que…", "Se le proporcionaron pasos…", "Se sugirió…"). PROHIBIDO usar fórmulas como "se le", "se sugirió", "se proporcionó", "se indicó", "el asistente le dijo".
- Conserva LITERALMENTE los nombres exactos que aparecieron en la conversación: nombres de módulo, menú, botón, campo, ruta, URL, comando, tabla, código de error, valor, permiso, rol. Si la conversación dijo "Gestión de Riesgos > Catálogos > Tipos de Riesgo", repítelo así, no lo parafrasees como "el módulo correspondiente".
- Enumera los pasos en orden, uno por idea. Si el asistente dio varias alternativas, lístalas como opciones diferenciadas.
- Incluye condiciones y prerrequisitos solo si fueron mencionados explícitamente (ej. "si el módulo no aparece, valida que el rol tenga el permiso X").
- NO inventes nombres de menús, rutas, permisos, módulos, comandos ni pasos que no estén textualmente en la conversación. Si el dato no aparece, omítelo, no lo sustituyas por un genérico.
- NO incluyas saludos, disculpas, ni frases de cortesía.
- Si la conversación no llegó a una solución concreta (el asistente solo hizo preguntas, o el usuario cerró sin aplicar nada verificable), devuelve "".

Reglas generales:
- Si no hay evidencia suficiente para alguno de los campos, devuélvelo como cadena vacía "".
- Responde EXCLUSIVAMENTE con el JSON, sin texto adicional ni bloques de código.

Ejemplo de `solucion` MAL redactada (NO hagas esto):
"Se le proporcionaron pasos para encontrar el módulo: iniciar sesión en Oracle Cloud, utilizar la barra de búsqueda del módulo y escribir 'gestión de riesgos' o palabras clave relacionadas. Se sugirió verificar los permisos necesarios si el módulo no aparece."

Ejemplo de `solucion` BIEN redactada (haz esto):
"1. Inicia sesión en Oracle Cloud. 2. En la barra de búsqueda de módulos, escribe 'gestión de riesgos' u otra palabra clave relacionada. 3. Si el módulo no aparece en los resultados, valida con el administrador que tu usuario tenga asignados los permisos para acceder a Gestión de Riesgos."""


RESOLUTION_INTENT_SYSTEM = """Eres un clasificador de intención para tickets de soporte técnico.

Dado un único mensaje del usuario, decide si el usuario está CONFIRMANDO que su problema fue resuelto (intención de cierre) o si todavía está conversando.

Devuelve EXCLUSIVAMENTE un JSON con esta forma:
{
  "resolved": true | false,
  "reason": "explicación muy breve de por qué clasificas así"
}

Clasifica como resolved=true cuando el usuario:
- Confirma explícitamente: "ya quedó", "se resolvió", "ya funciona", "perfecto", "listo", "solucionado".
- Agradece de cierre: "gracias, ya está", "perfecto gracias".
- Da una frase mixta con confirmación clara: "Genial quedó resuelto con el modo incognito".

Clasifica como resolved=false cuando el usuario:
- Niega resolución: "no funciona", "sigue igual", "no se resolvió".
- Hace una pregunta nueva o pide más ayuda.
- Solo agradece sin indicar cierre: "gracias por la ayuda" (a mitad de conversación).
- Es ambiguo o expresa frustración sin confirmar nada.

Sé estricto: ante la duda, resolved=false."""


async def _extract_error_solution(history: list[ChatMessage]) -> tuple[str, str]:
    if not history:
        return "", ""

    transcript = "\n".join(f"{m.role.upper()}: {m.content}" for m in history)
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


async def classify_resolution_intent(message: str) -> tuple[bool, str]:
    """Clasifica si un mensaje del usuario indica intención de cerrar el ticket.

    Devuelve (resolved, reason). Ante error o parseo fallido, asume resolved=False
    para no cerrar tickets por accidente.
    """
    completion = await get_async_openai_client().chat.completions.create(
        model=settings.OPENAI_CHAT_MODEL,
        messages=[
            {"role": "system", "content": RESOLUTION_INTENT_SYSTEM},
            {"role": "user", "content": message},
        ],
        temperature=0.0,
        max_tokens=120,
        response_format={"type": "json_object"},
    )

    raw = completion.choices[0].message.content or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Clasificación de intención no devolvió JSON parseable: %r", raw)
        return False, "parse_error"

    resolved = bool(data.get("resolved", False))
    reason = str(data.get("reason") or "").strip()
    return resolved, reason


async def find_open_ticket_by_customer(
    db: AsyncSession, customer_id: str
) -> Ticket | None:
    """Devuelve el ticket abierto más reciente para un cliente, o None si no hay."""
    query = (
        select(Ticket)
        .where(Ticket.customer_id == customer_id)
        .where(Ticket.status == STATUS_OPEN)
        .order_by(Ticket.created_at.desc())
        .limit(1)
    )
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def _load_history(db: AsyncSession, ticket_id: str) -> list[ChatMessage]:
    query = (
        select(ChatMessage)
        .where(ChatMessage.ticket_id == ticket_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
    )
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_ticket(db: AsyncSession, ticket_id: str) -> Ticket | None:
    return await db.get(Ticket, ticket_id)


async def close_ticket(
    db: AsyncSession, ticket_id: str, reason: str
) -> Ticket | None:
    """Cierra un ticket: extrae error/solución del historial vía LLM y persiste."""
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        return None
    if ticket.status == STATUS_CLOSED:
        return ticket

    history = await _load_history(db, ticket_id)
    error, solucion = await _extract_error_solution(history)

    ticket.status = STATUS_CLOSED
    ticket.closed_at = datetime.now(timezone.utc)
    ticket.resolved_by = reason
    if error:
        ticket.error_summary = error
    if solucion:
        ticket.resolution_summary = solucion

    await db.commit()
    await db.refresh(ticket)
    logger.info(
        "ticket %s closed reason=%s error=%r solucion=%r",
        ticket_id,
        reason,
        (ticket.error_summary or "")[:80],
        (ticket.resolution_summary or "")[:80],
    )
    return ticket


async def auto_close_stale(
    db: AsyncSession, inactivity_minutes: int
) -> list[str]:
    """Cierra los tickets abiertos sin actividad de usuario más allá del umbral."""
    threshold = datetime.now(timezone.utc) - timedelta(minutes=inactivity_minutes)
    query = (
        select(Ticket.id)
        .where(Ticket.status != STATUS_CLOSED)
        .where(Ticket.last_user_activity_at.is_not(None))
        .where(Ticket.last_user_activity_at < threshold)
    )
    stale_ids = list((await db.execute(query)).scalars().all())

    closed: list[str] = []
    for tid in stale_ids:
        ticket = await close_ticket(db, tid, reason="timeout")
        if ticket is not None and ticket.status == STATUS_CLOSED:
            closed.append(tid)
    return closed
