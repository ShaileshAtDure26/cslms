-- CSLMS 0018 — Phase 9.3: customer satisfaction (CSAT), one rating per request
CREATE TABLE csat_responses (
    ticket_id       UUID PRIMARY KEY,
    organization_id UUID NOT NULL,
    user_id         UUID NOT NULL REFERENCES users(id),
    rating          SMALLINT NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment         TEXT NOT NULL DEFAULT '' CHECK (length(comment) <= 2000),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);
CREATE INDEX idx_csat_org_time ON csat_responses (organization_id, created_at);
ALTER TABLE csat_responses ENABLE ROW LEVEL SECURITY;
CREATE POLICY csat_tenant ON csat_responses FOR ALL
    USING (cslms_sec.can_see_org(organization_id)) WITH CHECK (cslms_sec.can_see_org(organization_id));
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE ON csat_responses TO cslms_app;
  END IF;
END $$;
