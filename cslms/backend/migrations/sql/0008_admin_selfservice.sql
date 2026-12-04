-- =====================================================================
-- CSLMS 0008 — Phase 5: invitations / password reset, customer self-service
-- =====================================================================

-- Single-use account tokens. Only the SHA-256 is used for lookup; the raw token is
-- kept encrypted ONLY until the outbox dispatcher has rendered the e-mail, then nulled.
CREATE TYPE user_token_purpose AS ENUM ('invite', 'password_reset');
CREATE TABLE user_tokens (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    purpose         user_token_purpose NOT NULL,
    token_hash      CHAR(64) NOT NULL UNIQUE,
    token_enc       TEXT,
    expires_at      TIMESTAMPTZ NOT NULL,
    used_at         TIMESTAMPTZ,
    created_by      UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_user_tokens_user ON user_tokens(user_id, purpose) WHERE used_at IS NULL;
ALTER TABLE user_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY user_tokens_insert ON user_tokens FOR INSERT WITH CHECK (cslms_sec.can_see_org(organization_id));
CREATE POLICY user_tokens_system ON user_tokens FOR ALL
    USING (cslms_sec.principal_kind() = 'system') WITH CHECK (cslms_sec.principal_kind() = 'system');

-- Notifications carrying secrets (invite / reset links) are e-mail only, may go to
-- not-yet-active users, and have their body redacted after delivery.
ALTER TABLE notifications ADD COLUMN purpose VARCHAR(20) NOT NULL DEFAULT 'activity';

-- Customer org admins (customer_manager) manage customer roles inside their own org only.
DROP POLICY user_roles_customer_invite ON user_roles;
CREATE POLICY user_roles_customer_insert ON user_roles FOR INSERT WITH CHECK (
    cslms_sec.principal_kind() = 'customer' AND role_code IN ('customer_user', 'customer_manager')
    AND scope_type = 'organization' AND scope_id = cslms_sec.current_tenant());
CREATE POLICY user_roles_customer_read ON user_roles FOR SELECT USING (
    cslms_sec.principal_kind() = 'customer' AND scope_type = 'organization' AND scope_id = cslms_sec.current_tenant());
CREATE POLICY user_roles_customer_delete ON user_roles FOR DELETE USING (
    cslms_sec.principal_kind() = 'customer' AND role_code IN ('customer_user', 'customer_manager')
    AND scope_type = 'organization' AND scope_id = cslms_sec.current_tenant());

-- Seed default system settings (security, mail, branding). Values are JSON documents.
INSERT INTO system_settings (key, value) VALUES
  ('security', '{"password_min_length": 12, "login_max_failures": 5, "lockout_minutes": 15,
                 "staff_mfa_required": false, "invite_valid_hours": 72, "reset_valid_minutes": 60}'),
  ('mail', '{"from_name": "CSLMS", "from_address": ""}'),
  ('branding', '{"product_name": "CSLMS", "portal_title": "Customer Portal", "support_email": "",
                 "portal_welcome": "Track and submit your requests."}')
ON CONFLICT (key) DO NOTHING;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON user_tokens TO cslms_app;
  END IF;
END $$;
