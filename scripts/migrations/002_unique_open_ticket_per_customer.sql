-- Garantiza a nivel de BD que un cliente no tenga más de un ticket abierto en simultáneo.
-- Defiende contra carreras al crear tickets concurrentemente para el mismo customer_id.

CREATE UNIQUE INDEX IF NOT EXISTS ix_tickets_one_open_per_customer
    ON tickets (customer_id)
    WHERE status = 'open' AND customer_id IS NOT NULL;
