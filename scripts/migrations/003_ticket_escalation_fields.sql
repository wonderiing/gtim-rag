-- Agrega los campos necesarios para la elevación de tickets a L2.
-- Idempotente: usa IF NOT EXISTS.

ALTER TABLE tickets
    ADD COLUMN IF NOT EXISTS escalated_at      TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS escalation_reason VARCHAR;

CREATE INDEX IF NOT EXISTS ix_tickets_escalated_at
    ON tickets (escalated_at)
    WHERE escalated_at IS NOT NULL;
