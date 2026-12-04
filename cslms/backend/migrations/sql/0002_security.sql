-- =====================================================================
-- CSLMS 0002 — Row-Level Security, privileges (AUTH-01..03, SEC-02/03)
--
-- Session context (set per transaction with set_config(..., true) by the
-- API; never from client input — AUTH-02):
--   app.principal_kind  'customer' | 'staff' | 'system'
--   app.tenant_id       customer's organization UUID
--   app.staff_scope     '*' or comma-separated organization UUIDs
--   app.user_id         acting user UUID
-- Missing context ⇒ helper functions return FALSE ⇒ zero rows (fail closed, F-06).
-- The application role does NOT own the tables and has no BYPASSRLS.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS cslms_sec;

CREATE FUNCTION cslms_sec.principal_kind() RETURNS text LANGUAGE sql STABLE AS $$
  SELECT COALESCE(NULLIF(current_setting('app.principal_kind', true), ''), 'none')
$$;

CREATE FUNCTION cslms_sec.is_staff() RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT cslms_sec.principal_kind() IN ('staff', 'system')
$$;

CREATE FUNCTION cslms_sec.current_tenant() RETURNS uuid LANGUAGE sql STABLE AS $$
  SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid
$$;

CREATE FUNCTION cslms_sec.can_see_org(org uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT CASE cslms_sec.principal_kind()
    WHEN 'system'   THEN TRUE
    WHEN 'staff'    THEN COALESCE(current_setting('app.staff_scope', true), '') = '*'
                         OR org = ANY (string_to_array(NULLIF(current_setting('app.staff_scope', true), ''), ',')::uuid[])
    WHEN 'customer' THEN org IS NOT NULL AND org = cslms_sec.current_tenant()
    ELSE FALSE
  END
$$;

-- Trigger functions that must see rows across tenants run as the owner.
ALTER FUNCTION trg_audit_chain()             SECURITY DEFINER SET search_path = public, pg_temp;
ALTER FUNCTION trg_ticket_refs_same_tenant() SECURITY DEFINER SET search_path = public, pg_temp;

-- ---------------------------------------------------------------------
-- Tenant-scoped tables
-- ---------------------------------------------------------------------
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY org_visibility ON organizations FOR SELECT USING (cslms_sec.can_see_org(id));
-- Separate write policies: a FOR ALL policy would be OR-ed into SELECT and
-- widen visibility for scope-restricted staff.
CREATE POLICY org_insert ON organizations FOR INSERT WITH CHECK (cslms_sec.is_staff());
CREATE POLICY org_update ON organizations FOR UPDATE
    USING (cslms_sec.is_staff() AND cslms_sec.can_see_org(id)) WITH CHECK (cslms_sec.is_staff());

ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY users_visibility ON users FOR SELECT USING (
    cslms_sec.can_see_org(organization_id)
    -- staff may see staff of the internal org (assignees, authors)
    OR (cslms_sec.is_staff() AND kind = 'staff'));
CREATE POLICY users_write ON users FOR ALL
    USING (cslms_sec.can_see_org(organization_id))
    WITH CHECK (cslms_sec.can_see_org(organization_id));

ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation_policy ON tickets FOR ALL
    USING (cslms_sec.can_see_org(organization_id))
    WITH CHECK (cslms_sec.can_see_org(organization_id));

-- Dual-channel separation at the engine level (AUTH-04, SEC-T06).
ALTER TABLE ticket_comments ENABLE ROW LEVEL SECURITY;
CREATE POLICY comments_isolation ON ticket_comments FOR ALL
    USING (cslms_sec.can_see_org(organization_id) AND (cslms_sec.is_staff() OR NOT is_internal))
    WITH CHECK (cslms_sec.can_see_org(organization_id) AND (cslms_sec.is_staff() OR NOT is_internal));

ALTER TABLE ticket_attachments ENABLE ROW LEVEL SECURITY;
CREATE POLICY attachments_isolation ON ticket_attachments FOR ALL
    USING (cslms_sec.can_see_org(organization_id) AND (cslms_sec.is_staff() OR NOT is_internal))
    WITH CHECK (cslms_sec.can_see_org(organization_id) AND (cslms_sec.is_staff() OR NOT is_internal));

ALTER TABLE ticket_watchers ENABLE ROW LEVEL SECURITY;
CREATE POLICY watchers_isolation ON ticket_watchers FOR ALL
    USING (cslms_sec.can_see_org(organization_id)) WITH CHECK (cslms_sec.can_see_org(organization_id));

-- Transition history: customers never read it directly (they get a
-- customer-safe projection through the API), but their own transitions
-- (reopen / confirm) must be insertable.
ALTER TABLE ticket_transitions ENABLE ROW LEVEL SECURITY;
CREATE POLICY transitions_read ON ticket_transitions FOR SELECT
    USING (cslms_sec.is_staff() AND cslms_sec.can_see_org(organization_id));
CREATE POLICY transitions_insert ON ticket_transitions FOR INSERT
    WITH CHECK (cslms_sec.can_see_org(organization_id));

ALTER TABLE sla_clocks ENABLE ROW LEVEL SECURITY;
CREATE POLICY sla_clocks_isolation ON sla_clocks FOR ALL
    USING (cslms_sec.can_see_org(organization_id)) WITH CHECK (cslms_sec.can_see_org(organization_id));

ALTER TABLE key_counters ENABLE ROW LEVEL SECURITY;
CREATE POLICY key_counters_isolation ON key_counters FOR ALL
    USING (cslms_sec.can_see_org(organization_id)) WITH CHECK (cslms_sec.can_see_org(organization_id));

ALTER TABLE saved_searches ENABLE ROW LEVEL SECURITY;
CREATE POLICY saved_searches_isolation ON saved_searches FOR ALL
    USING (cslms_sec.can_see_org(organization_id)
           AND (is_shared OR owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (cslms_sec.can_see_org(organization_id)
           AND owner_id = NULLIF(current_setting('app.user_id', true), '')::uuid);

ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;
CREATE POLICY notifications_isolation ON notifications FOR ALL
    USING (cslms_sec.principal_kind() = 'system'
           OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid)
    WITH CHECK (cslms_sec.principal_kind() = 'system');

ALTER TABLE webhook_subscriptions ENABLE ROW LEVEL SECURITY;
CREATE POLICY webhook_subs_isolation ON webhook_subscriptions FOR ALL
    USING (cslms_sec.is_staff() AND (organization_id IS NULL OR cslms_sec.can_see_org(organization_id)))
    WITH CHECK (cslms_sec.is_staff());

-- Customers can see a project only if their org is subscribed to it.
ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
CREATE POLICY projects_visibility ON projects FOR SELECT USING (
    cslms_sec.is_staff()
    OR EXISTS (SELECT 1 FROM project_customers pc
               WHERE pc.project_id = projects.id AND pc.organization_id = cslms_sec.current_tenant()));
CREATE POLICY projects_write ON projects FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());

ALTER TABLE project_customers ENABLE ROW LEVEL SECURITY;
CREATE POLICY project_customers_visibility ON project_customers FOR SELECT
    USING (cslms_sec.can_see_org(organization_id));
CREATE POLICY project_customers_write ON project_customers FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());

ALTER TABLE components ENABLE ROW LEVEL SECURITY;
CREATE POLICY components_visibility ON components FOR SELECT USING (
    cslms_sec.is_staff()
    OR (is_customer_visible AND EXISTS (SELECT 1 FROM project_customers pc
        WHERE pc.project_id = components.project_id AND pc.organization_id = cslms_sec.current_tenant())));
CREATE POLICY components_write ON components FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());

-- Audit: anyone acting may append; only staff (auditor permission checked in
-- the API) can read, and only within their tenant scope.
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_insert ON audit_logs FOR INSERT WITH CHECK (cslms_sec.principal_kind() <> 'none');
CREATE POLICY audit_read ON audit_logs FOR SELECT USING (
    cslms_sec.is_staff() AND (organization_id IS NULL OR cslms_sec.can_see_org(organization_id)));

-- Outbox: any authenticated action may enqueue; only the worker (system) reads.
ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY outbox_insert ON outbox_events FOR INSERT WITH CHECK (cslms_sec.principal_kind() <> 'none');
CREATE POLICY outbox_system ON outbox_events FOR ALL
    USING (cslms_sec.principal_kind() = 'system') WITH CHECK (cslms_sec.principal_kind() = 'system');

-- Refresh tokens: only system context (auth service) touches them.
ALTER TABLE refresh_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY refresh_tokens_system ON refresh_tokens FOR ALL
    USING (cslms_sec.principal_kind() = 'system') WITH CHECK (cslms_sec.principal_kind() = 'system');

ALTER TABLE user_roles ENABLE ROW LEVEL SECURITY;
CREATE POLICY user_roles_read ON user_roles FOR SELECT USING (
    cslms_sec.is_staff() OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
CREATE POLICY user_roles_write ON user_roles FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());
-- Customer managers inviting end-users: the ONLY grant a customer session can write.
CREATE POLICY user_roles_customer_invite ON user_roles FOR INSERT WITH CHECK (
    cslms_sec.principal_kind() = 'customer' AND role_code = 'customer_user'
    AND scope_type = 'organization' AND scope_id = cslms_sec.current_tenant());

-- ---------------------------------------------------------------------
-- Internal-only engineering tables: invisible to customer principals.
-- (Customer-safe projections are produced by the API from staff context.)
-- ---------------------------------------------------------------------
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'ticket_links', 'requirement_specs', 'effort_estimates', 'freeze_windows',
    'ccb_reviews', 'ccb_votes', 'boards', 'sprints', 'scm_repositories', 'scm_links',
    'inbound_webhook_deliveries', 'test_suites', 'test_cases', 'test_case_links',
    'builds', 'test_runs', 'test_results', 'releases', 'release_items', 'deployments',
    'environments', 'sla_pauses', 'sla_escalations', 'system_settings',
    'products', 'business_calendars', 'calendar_holidays', 'sla_policies']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY %I ON %I FOR ALL USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff())',
                   t || '_staff_only', t);
  END LOOP;
END $$;

-- Lookup tables needed to resolve permissions for every principal.
-- roles / permissions / role_permissions have no tenant data: no RLS.

-- ---------------------------------------------------------------------
-- Privileges for the application role (created by deploy bootstrap).
-- ---------------------------------------------------------------------
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT USAGE ON SCHEMA public, cslms_sec TO cslms_app;
    GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA cslms_sec TO cslms_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO cslms_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO cslms_app;
    -- Immutable records: second wall behind the triggers (F-07, CCB-04, REL-05).
    REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs, ccb_votes, deployments FROM cslms_app;
    REVOKE UPDATE, DELETE ON ticket_transitions FROM cslms_app;
    REVOKE INSERT, UPDATE, DELETE ON roles, permissions, role_permissions FROM cslms_app;
  ELSE
    RAISE WARNING 'role cslms_app not found: grants skipped (run deploy/postgres/init first)';
  END IF;
END $$;
