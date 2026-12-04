-- =====================================================================
-- CSLMS 0006 — Phase 4: API tokens (CI/CD service accounts), QA runs, releases
-- =====================================================================
CREATE TABLE api_tokens (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,   -- a 'service' user
    name          VARCHAR(100) NOT NULL,
    prefix        CHAR(12) NOT NULL,                  -- shown in UIs/logs; never the secret
    token_hash    CHAR(64) NOT NULL UNIQUE,           -- SHA-256 of the full token
    expires_at    TIMESTAMPTZ NOT NULL,
    last_used_at  TIMESTAMPTZ,
    revoked_at    TIMESTAMPTZ,
    created_by    UUID NOT NULL REFERENCES users(id),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_api_tokens_user ON api_tokens(user_id) WHERE revoked_at IS NULL;
ALTER TABLE api_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY api_tokens_admin ON api_tokens FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());

-- QA runs: lifecycle + optional release (QA-08 regression runs)
CREATE TYPE test_run_status AS ENUM ('planned', 'in_progress', 'completed');
ALTER TABLE test_runs ADD COLUMN status test_run_status NOT NULL DEFAULT 'in_progress';
ALTER TABLE test_runs ADD COLUMN release_id UUID REFERENCES releases(id);
ALTER TABLE test_runs ADD COLUMN planned_case_ids UUID[] NOT NULL DEFAULT '{}';
CREATE INDEX idx_test_runs_release ON test_runs(release_id) WHERE release_id IS NOT NULL;
CREATE INDEX idx_test_results_case ON test_results(test_case_id, executed_at DESC);

-- Releases: readiness evidence frozen at approval time (REL-02 audit trail)
ALTER TABLE releases ADD COLUMN readiness_report JSONB;
ALTER TABLE releases ADD COLUMN approved_by UUID REFERENCES users(id);
ALTER TABLE releases ADD COLUMN approved_at TIMESTAMPTZ;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON api_tokens TO cslms_app;
  END IF;
END $$;
