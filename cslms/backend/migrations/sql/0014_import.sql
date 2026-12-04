-- =====================================================================
-- CSLMS 0014 — Phase 8.6: import from CSV / Jira (idempotent per source key)
-- =====================================================================
CREATE TABLE import_records (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    source          VARCHAR(20) NOT NULL,              -- 'csv' | 'jira'
    external_key    VARCHAR(100) NOT NULL,             -- e.g. Jira issue id / key, or the CSV id column
    ticket_id       UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    imported_by     UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, source, external_key)
);
ALTER TABLE import_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY import_records_staff_only ON import_records FOR ALL
    USING (cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system')
    WITH CHECK (cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system');

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, DELETE ON import_records TO cslms_app;
  END IF;
END $$;
