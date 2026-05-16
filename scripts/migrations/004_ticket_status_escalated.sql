-- Introduce el status 'escalated' como tercer estado terminal desde el punto
-- de vista del bot. Backfilea filas que ya estaban marcadas como elevadas
-- con el flag escalated_at (modelo previo) y amplía el índice único para
-- que la invariante "un solo ticket vigente por cliente" cubra también
-- tickets elevados (no solo abiertos).

UPDATE tickets
SET status = 'escalated'
WHERE escalated_at IS NOT NULL
  AND status = 'open';

DROP INDEX IF EXISTS ix_tickets_one_open_per_customer;

CREATE UNIQUE INDEX IF NOT EXISTS ix_tickets_one_active_per_customer
    ON tickets (customer_id)
    WHERE status IN ('open', 'escalated') AND customer_id IS NOT NULL;
