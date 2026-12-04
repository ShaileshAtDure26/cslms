-- CSLMS 0017 — Phase 9.2: canned responses (staff reply templates)
CREATE TABLE canned_responses (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID REFERENCES projects(id) ON DELETE CASCADE,          -- NULL = all projects
    title       VARCHAR(120) NOT NULL,
    body        TEXT NOT NULL CHECK (length(body) <= 20000),
    audience    VARCHAR(10) NOT NULL CHECK (audience IN ('public', 'internal')),
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_by  UUID REFERENCES users(id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE canned_responses ENABLE ROW LEVEL SECURITY;
CREATE POLICY canned_responses_staff_only ON canned_responses FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE ON canned_responses TO cslms_app;
  END IF;
END $$;
