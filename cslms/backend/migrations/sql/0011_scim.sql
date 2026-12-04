-- =====================================================================
-- CSLMS 0011 — Phase 8.2: automatic user provisioning (SCIM 2.0)
-- =====================================================================

-- Per-organisation SCIM bearer tokens (only the SHA-256 is stored; shown once at creation).
CREATE TABLE scim_tokens (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name            VARCHAR(100) NOT NULL,
    prefix          VARCHAR(20) NOT NULL,
    token_hash      CHAR(64) NOT NULL UNIQUE,
    created_by      UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    expires_at      TIMESTAMPTZ NOT NULL,
    last_used_at    TIMESTAMPTZ,
    revoked_at      TIMESTAMPTZ
);
CREATE INDEX idx_scim_tokens_org ON scim_tokens (organization_id);
ALTER TABLE scim_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY scim_tokens_access ON scim_tokens FOR ALL
    USING (cslms_sec.principal_kind() = 'system' OR cslms_sec.can_see_org(organization_id))
    WITH CHECK (cslms_sec.principal_kind() = 'system' OR cslms_sec.can_see_org(organization_id));

-- The directory's own identifier for a user (SCIM externalId), unique per organisation.
ALTER TABLE users ADD COLUMN scim_external_id VARCHAR(255);
CREATE UNIQUE INDEX uq_users_scim_external ON users (organization_id, scim_external_id) WHERE scim_external_id IS NOT NULL;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON scim_tokens TO cslms_app;
  END IF;
END $$;
