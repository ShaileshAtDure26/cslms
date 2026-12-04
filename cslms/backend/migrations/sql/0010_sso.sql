-- =====================================================================
-- CSLMS 0010 — Phase 8.1: single sign-on (OpenID Connect)
-- =====================================================================

-- One identity provider per organisation (customer or internal). The IdP proves identity;
-- CSLMS still decides access: SSO only signs in accounts that already exist in that org
-- (invited or active), unless just-in-time provisioning is explicitly enabled (customers only).
CREATE TABLE identity_providers (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id     UUID NOT NULL UNIQUE REFERENCES organizations(id) ON DELETE CASCADE,
    kind                VARCHAR(10) NOT NULL DEFAULT 'oidc' CHECK (kind IN ('oidc')),
    display_name        VARCHAR(100) NOT NULL,
    issuer              VARCHAR(500) NOT NULL,
    client_id           VARCHAR(255) NOT NULL,
    client_secret_enc   TEXT NOT NULL,                       -- Fernet-encrypted
    scopes              VARCHAR(255) NOT NULL DEFAULT 'openid email profile',
    email_domains       TEXT[] NOT NULL DEFAULT '{}',        -- home-realm discovery
    trust_email         BOOLEAN NOT NULL DEFAULT FALSE,      -- IdP verifies e-mail even without email_verified (e.g. Entra ID)
    enforce_sso         BOOLEAN NOT NULL DEFAULT FALSE,      -- passwords disabled for this org
    jit_provisioning    BOOLEAN NOT NULL DEFAULT FALSE,      -- create unknown users (customer orgs only, as end-users)
    is_enabled          BOOLEAN NOT NULL DEFAULT TRUE,
    created_by          UUID REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_idp_domains ON identity_providers USING GIN (email_domains);
ALTER TABLE identity_providers ENABLE ROW LEVEL SECURITY;
CREATE POLICY identity_providers_staff ON identity_providers FOR ALL
    USING (cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system')
    WITH CHECK (cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system');

-- Login attempts in flight: state (hashed), nonce and PKCE verifier. Single use, 10-minute life.
CREATE TABLE sso_login_states (
    state_hash          CHAR(64) PRIMARY KEY,
    idp_id              UUID NOT NULL REFERENCES identity_providers(id) ON DELETE CASCADE,
    nonce               VARCHAR(100) NOT NULL,
    code_verifier_enc   TEXT NOT NULL,
    app                 VARCHAR(10) NOT NULL CHECK (app IN ('portal', 'workspace')),
    login_hint          VARCHAR(320),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE sso_login_states ENABLE ROW LEVEL SECURITY;
CREATE POLICY sso_login_states_system ON sso_login_states FOR ALL
    USING (cslms_sec.principal_kind() = 'system') WITH CHECK (cslms_sec.principal_kind() = 'system');

-- Link between a CSLMS user and the IdP subject (stable 'sub' claim).
ALTER TABLE users ADD COLUMN external_idp_id UUID REFERENCES identity_providers(id) ON DELETE SET NULL;
ALTER TABLE users ADD COLUMN external_subject VARCHAR(255);
CREATE UNIQUE INDEX uq_users_external ON users (external_idp_id, external_subject) WHERE external_subject IS NOT NULL;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON identity_providers, sso_login_states TO cslms_app;
  END IF;
END $$;
