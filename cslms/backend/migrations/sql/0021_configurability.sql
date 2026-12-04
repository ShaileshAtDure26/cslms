-- CSLMS 0021 — Phase 7: custom fields and project workflow rules.
-- Project rules only ADD requirements to the fixed transition matrix (app/modules/workflow/fsm.py);
-- the compliance guards there are never removable.

CREATE TABLE custom_field_defs (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id        UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    key               VARCHAR(40) NOT NULL CHECK (key ~ '^[a-z][a-z0-9_]{1,39}$'),
    label             VARCHAR(80) NOT NULL,
    help_text         VARCHAR(300) NOT NULL DEFAULT '',
    field_type        VARCHAR(12) NOT NULL CHECK (field_type IN
                        ('text', 'long_text', 'number', 'date', 'select', 'multi_select', 'checkbox', 'url', 'user')),
    options           JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(options) = 'array'),
    applies_to        TEXT[] NOT NULL DEFAULT '{}',          -- work item types; empty = all
    required_on_create BOOLEAN NOT NULL DEFAULT FALSE,
    audience          VARCHAR(10) NOT NULL DEFAULT 'internal' CHECK (audience IN ('internal', 'customer')),
    customer_editable BOOLEAN NOT NULL DEFAULT FALSE CHECK (NOT customer_editable OR audience = 'customer'),
    position          INTEGER NOT NULL DEFAULT 0,
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    created_by        UUID REFERENCES users(id),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, key)
);
ALTER TABLE custom_field_defs ENABLE ROW LEVEL SECURITY;
-- Customers see only active customer-visible fields of projects their organisation subscribes to.
CREATE POLICY cfd_read ON custom_field_defs FOR SELECT USING (
    cslms_sec.is_staff()
    OR (audience = 'customer' AND is_active AND EXISTS (
        SELECT 1 FROM project_customers pc
         WHERE pc.project_id = custom_field_defs.project_id AND cslms_sec.can_see_org(pc.organization_id))));
CREATE POLICY cfd_insert ON custom_field_defs FOR INSERT WITH CHECK (cslms_sec.is_staff());
CREATE POLICY cfd_update ON custom_field_defs FOR UPDATE USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());

CREATE TABLE ticket_field_values (
    ticket_id       UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    field_id        UUID NOT NULL REFERENCES custom_field_defs(id),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    is_internal     BOOLEAN NOT NULL,                      -- copied from the definition's audience
    value           JSONB NOT NULL,
    value_text      TEXT GENERATED ALWAYS AS (value #>> '{}') STORED,
    updated_by      UUID REFERENCES users(id),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (ticket_id, field_id)
);
CREATE INDEX ticket_field_values_field ON ticket_field_values (field_id, value_text);
CREATE INDEX ticket_field_values_gin ON ticket_field_values USING gin (value jsonb_path_ops);
ALTER TABLE ticket_field_values ENABLE ROW LEVEL SECURITY;
-- Same rule as internal comments (SEC-T06): customers never see internal values.
CREATE POLICY tfv_isolation ON ticket_field_values FOR ALL
    USING (cslms_sec.can_see_org(organization_id) AND (cslms_sec.is_staff() OR NOT is_internal))
    WITH CHECK (cslms_sec.can_see_org(organization_id) AND (cslms_sec.is_staff() OR NOT is_internal));

-- Project workflow rules: current version + immutable history.
CREATE TABLE workflow_schemes (
    project_id  UUID PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    version     INTEGER NOT NULL,
    rules       JSONB NOT NULL,
    updated_by  UUID REFERENCES users(id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE workflow_scheme_versions (
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version     INTEGER NOT NULL,
    rules       JSONB NOT NULL,
    note        VARCHAR(300) NOT NULL DEFAULT '',
    changed_by  UUID REFERENCES users(id),
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id, version)
);
ALTER TABLE workflow_schemes ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_scheme_versions ENABLE ROW LEVEL SECURITY;
CREATE POLICY ws_staff ON workflow_schemes FOR ALL USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());
CREATE POLICY wsv_read ON workflow_scheme_versions FOR SELECT USING (cslms_sec.is_staff());
CREATE POLICY wsv_insert ON workflow_scheme_versions FOR INSERT WITH CHECK (cslms_sec.is_staff());

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE ON custom_field_defs, workflow_schemes TO cslms_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ticket_field_values TO cslms_app;
    GRANT SELECT, INSERT ON workflow_scheme_versions TO cslms_app;   -- history is append-only
  END IF;
END $$;
