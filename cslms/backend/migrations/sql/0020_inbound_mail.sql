-- CSLMS 0020 — Phase 9.5: e-mail-to-ticket log (idempotency + audit of every inbound message)
CREATE TABLE inbound_mails (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id      VARCHAR(500) NOT NULL UNIQUE,
    from_address    VARCHAR(320) NOT NULL,
    to_address      VARCHAR(320) NOT NULL DEFAULT '',
    subject         VARCHAR(500) NOT NULL DEFAULT '',
    outcome         VARCHAR(20) NOT NULL CHECK (outcome IN ('created', 'replied', 'rejected')),
    reason          VARCHAR(200),
    user_id         UUID REFERENCES users(id),
    ticket_id       UUID REFERENCES tickets(id) ON DELETE SET NULL,
    received_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE inbound_mails ENABLE ROW LEVEL SECURITY;
CREATE POLICY inbound_mails_system ON inbound_mails FOR ALL
    USING (cslms_sec.principal_kind() = 'system' OR cslms_sec.is_staff())
    WITH CHECK (cslms_sec.principal_kind() = 'system');
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT ON inbound_mails TO cslms_app;
  END IF;
END $$;
