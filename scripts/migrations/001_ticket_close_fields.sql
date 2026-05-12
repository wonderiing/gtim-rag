-- Agrega los campos necesarios para el cierre de tickets con extracción LLM.
-- Idempotente: usa IF NOT EXISTS.

ALTER TABLE tickets
    ADD COLUMN IF NOT EXISTS last_user_activity_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS error_summary         TEXT,
    ADD COLUMN IF NOT EXISTS resolved_by           VARCHAR;

-- Seed: para tickets existentes, inicializa last_user_activity_at con el último mensaje del usuario.
UPDATE tickets t
SET last_user_activity_at = sub.last_msg
FROM (
    SELECT ticket_id, MAX(created_at) AS last_msg
    FROM chat_messages
    WHERE role = 'user'
    GROUP BY ticket_id
) sub
WHERE t.id = sub.ticket_id
  AND t.last_user_activity_at IS NULL;
