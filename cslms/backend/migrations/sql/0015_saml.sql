-- =====================================================================
-- CSLMS 0015 — Phase 8.7: SAML 2.0 identity providers
-- =====================================================================
ALTER TABLE identity_providers DROP CONSTRAINT identity_providers_kind_check;
ALTER TABLE identity_providers ADD CONSTRAINT identity_providers_kind_check CHECK (kind IN ('oidc', 'saml'));
ALTER TABLE identity_providers ALTER COLUMN issuer DROP NOT NULL;
ALTER TABLE identity_providers ALTER COLUMN client_id DROP NOT NULL;
ALTER TABLE identity_providers ALTER COLUMN client_secret_enc DROP NOT NULL;
ALTER TABLE identity_providers ADD COLUMN saml_entity_id VARCHAR(500);      -- the IdP's entityID (Issuer)
ALTER TABLE identity_providers ADD COLUMN saml_sso_url VARCHAR(500);        -- HTTP-Redirect SSO endpoint
ALTER TABLE identity_providers ADD COLUMN saml_certificate TEXT;            -- IdP signing certificate (PEM, public)
ALTER TABLE identity_providers ADD CONSTRAINT identity_providers_kind_fields CHECK (
    (kind = 'oidc' AND issuer IS NOT NULL AND client_id IS NOT NULL AND client_secret_enc IS NOT NULL)
 OR (kind = 'saml' AND saml_entity_id IS NOT NULL AND saml_sso_url IS NOT NULL AND saml_certificate IS NOT NULL));
