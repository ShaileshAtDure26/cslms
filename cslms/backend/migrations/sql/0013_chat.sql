-- =====================================================================
-- CSLMS 0013 — Phase 8.5: Slack / Microsoft Teams channels on the webhook pipeline
-- =====================================================================
-- format 'cslms' = signed JSON (unchanged). For 'slack' / 'teams' the incoming-webhook URL is itself a
-- credential: it is stored encrypted in `secret`, and `url` only holds a masked display form.
ALTER TABLE webhook_subscriptions ADD COLUMN format VARCHAR(10) NOT NULL DEFAULT 'cslms'
    CHECK (format IN ('cslms', 'slack', 'teams'));
ALTER TABLE webhook_subscriptions ADD COLUMN name VARCHAR(100) NOT NULL DEFAULT '';
ALTER TABLE webhook_subscriptions ADD COLUMN project_id UUID REFERENCES projects(id) ON DELETE CASCADE;
