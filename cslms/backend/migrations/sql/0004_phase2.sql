-- =====================================================================
-- CSLMS 0004 — Phase 2: outbound webhook delivery log, notification read
-- =====================================================================
CREATE TABLE webhook_deliveries (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subscription_id UUID NOT NULL REFERENCES webhook_subscriptions(id) ON DELETE CASCADE,
    event_id        UUID NOT NULL REFERENCES outbox_events(id),
    event_type      VARCHAR(100) NOT NULL,
    body            JSONB NOT NULL,                       -- minimal payload, frozen at enqueue
    status          delivery_status NOT NULL DEFAULT 'pending',
    attempts        INT NOT NULL DEFAULT 0,
    response_code   INT,
    last_error      TEXT,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    delivered_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (subscription_id, event_id)                    -- idempotent enqueue
);
CREATE INDEX idx_webhook_deliveries_due ON webhook_deliveries(next_attempt_at) WHERE status = 'pending';
ALTER TABLE webhook_deliveries ENABLE ROW LEVEL SECURITY;
CREATE POLICY webhook_deliveries_system ON webhook_deliveries FOR ALL
    USING (cslms_sec.principal_kind() = 'system' OR cslms_sec.is_staff())
    WITH CHECK (cslms_sec.principal_kind() = 'system');

CREATE INDEX idx_notifications_pending_email ON notifications(created_at)
    WHERE status = 'pending' AND channel = 'email';

-- Users may mark their OWN in-app notifications as read.
DROP POLICY notifications_isolation ON notifications;
CREATE POLICY notifications_read_own ON notifications FOR SELECT
    USING (cslms_sec.principal_kind() = 'system'
           OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY notifications_update_own ON notifications FOR UPDATE
    USING (cslms_sec.principal_kind() = 'system'
           OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (cslms_sec.principal_kind() = 'system'
           OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY notifications_write_system ON notifications FOR INSERT
    WITH CHECK (cslms_sec.principal_kind() = 'system');
CREATE POLICY notifications_delete_system ON notifications FOR DELETE
    USING (cslms_sec.principal_kind() = 'system');

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON webhook_deliveries TO cslms_app;
  END IF;
END $$;
