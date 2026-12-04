-- =====================================================================
-- CSLMS 0012 — Phase 8.4: erasure (anonymisation), legal hold, retention
-- =====================================================================
ALTER TABLE users ADD COLUMN erased_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN legal_hold_reason TEXT CHECK (length(legal_hold_reason) <= 500);
ALTER TABLE organizations ADD COLUMN legal_hold_reason TEXT CHECK (length(legal_hold_reason) <= 500);
CREATE INDEX idx_users_deactivated ON users (updated_at) WHERE status = 'deactivated' AND erased_at IS NULL;

INSERT INTO system_settings (key, value) VALUES
  ('retention', '{"session_days": 90, "notification_days": 365, "token_days": 30, "deactivated_user_days": 0}')
ON CONFLICT (key) DO NOTHING;

-- Erasure clears the free-text note of a person's time entries; minutes and dates stay immutable.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT UPDATE (note) ON work_logs TO cslms_app;
  END IF;
END $$;
