-- =====================================================================
-- CSLMS 0001 — Complete physical schema (all modules)
-- Spec: v2.0-FINAL §6.1, revalidated (docs/01-spec-revalidation.md)
-- Runs as the schema OWNER role. The application role (cslms_app) only
-- gets DML grants (0002) and is subject to RLS.
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS citext;

-- ---------------------------------------------------------------------
-- Enumerations
-- ---------------------------------------------------------------------
CREATE TYPE org_kind           AS ENUM ('internal', 'customer');
CREATE TYPE principal_kind     AS ENUM ('customer', 'staff', 'service');
CREATE TYPE user_status        AS ENUM ('invited', 'active', 'suspended', 'deactivated');
CREATE TYPE scope_type         AS ENUM ('global', 'organization', 'project');
CREATE TYPE work_item_type     AS ENUM ('request', 'defect', 'enhancement', 'incident',
                                        'epic', 'story', 'task', 'subtask');
CREATE TYPE work_item_status   AS ENUM (
    'new', 'triaged', 'in_analysis', 'pending_ccb', 'assigned',
    'in_progress', 'blocked', 'waiting_for_reporter', 'resolved',
    'in_verification', 'verified', 'released', 'closed', 'rejected',
    'reopened', 'duplicate');                                   -- F-01
CREATE TYPE severity_level     AS ENUM ('low', 'medium', 'high', 'critical');
CREATE TYPE priority_level     AS ENUM ('p4', 'p3', 'p2', 'p1');
CREATE TYPE link_type          AS ENUM ('parent_of', 'duplicates', 'blocks', 'relates_to',
                                        'implements', 'derived_from');
CREATE TYPE security_impact    AS ENUM ('none', 'low', 'medium', 'high');
CREATE TYPE estimate_discipline AS ENUM ('development', 'qa', 'devops', 'documentation');
CREATE TYPE ccb_status         AS ENUM ('open', 'approved', 'conditionally_approved', 'rejected', 'withdrawn');
CREATE TYPE ccb_decision       AS ENUM ('approve', 'reject', 'conditional');
CREATE TYPE ccb_threshold      AS ENUM ('simple_majority', 'unanimous');
CREATE TYPE scm_provider       AS ENUM ('github', 'gitlab', 'gitea');
CREATE TYPE scm_link_kind      AS ENUM ('commit', 'branch', 'pull_request');
CREATE TYPE env_kind           AS ENUM ('dev', 'qa', 'staging', 'production');
CREATE TYPE test_outcome       AS ENUM ('passed', 'failed', 'blocked', 'skipped');
CREATE TYPE test_run_source    AS ENUM ('manual', 'junit', 'cucumber');
CREATE TYPE release_status     AS ENUM ('planning', 'readiness_review', 'approved', 'released', 'cancelled');
CREATE TYPE sla_clock_kind     AS ENUM ('first_response', 'resolution');
CREATE TYPE sla_clock_status   AS ENUM ('running', 'paused', 'met', 'breached_running', 'breached_met', 'cancelled');
CREATE TYPE notify_channel     AS ENUM ('email', 'webhook', 'in_app');
CREATE TYPE delivery_status    AS ENUM ('pending', 'sent', 'failed', 'suppressed');
CREATE TYPE scan_status        AS ENUM ('pending', 'clean', 'infected', 'skipped');

-- ---------------------------------------------------------------------
-- Shared trigger: updated_at
-- ---------------------------------------------------------------------
CREATE FUNCTION trg_touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := clock_timestamp(); RETURN NEW; END $$;

-- =====================================================================
-- CORE: tenants, identity, RBAC
-- =====================================================================
CREATE TABLE organizations (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(255) NOT NULL CHECK (length(trim(name)) > 0),
    short_code    VARCHAR(10)  NOT NULL UNIQUE CHECK (short_code ~ '^[A-Z][A-Z0-9]{1,9}$'),
    kind          org_kind     NOT NULL DEFAULT 'customer',
    tenant_tier   VARCHAR(50)  NOT NULL DEFAULT 'standard',
    is_active     BOOLEAN      NOT NULL DEFAULT TRUE,
    settings      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    business_calendar_id UUID,                       -- FK added after calendars
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT clock_timestamp()
);
-- Exactly one internal (vendor) organization.
CREATE UNIQUE INDEX uq_single_internal_org ON organizations((kind)) WHERE kind = 'internal';
-- short_code is immutable (keys embed it).
CREATE FUNCTION trg_org_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.short_code <> OLD.short_code OR NEW.kind <> OLD.kind THEN
    RAISE EXCEPTION 'organizations.short_code/kind are immutable' USING ERRCODE = 'check_violation';
  END IF; RETURN NEW;
END $$;
CREATE TRIGGER org_immutable BEFORE UPDATE ON organizations FOR EACH ROW EXECUTE FUNCTION trg_org_immutable();
CREATE TRIGGER org_touch BEFORE UPDATE ON organizations FOR EACH ROW EXECUTE FUNCTION trg_touch_updated_at();

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    email           CITEXT NOT NULL UNIQUE,
    display_name    VARCHAR(255) NOT NULL,
    kind            principal_kind NOT NULL,
    status          user_status NOT NULL DEFAULT 'active',
    password_hash   TEXT,
    mfa_secret      TEXT,
    mfa_enabled     BOOLEAN NOT NULL DEFAULT FALSE,
    timezone        VARCHAR(64) NOT NULL DEFAULT 'UTC',
    failed_logins   INT NOT NULL DEFAULT 0,
    locked_until    TIMESTAMPTZ,
    last_login_at   TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_users_org ON users(organization_id);
CREATE TRIGGER users_touch BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION trg_touch_updated_at();
-- A user's tenant never changes (re-homing = new account, audited).
CREATE FUNCTION trg_tenant_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN
    RAISE EXCEPTION '%.organization_id is immutable', TG_TABLE_NAME USING ERRCODE = 'check_violation';
  END IF; RETURN NEW;
END $$;
CREATE TRIGGER users_tenant_immutable BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION trg_tenant_immutable();

CREATE TABLE roles (
    code            VARCHAR(50) PRIMARY KEY,
    name            VARCHAR(100) NOT NULL,
    principal_kind  principal_kind NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    is_system       BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE permissions (
    code        VARCHAR(80) PRIMARY KEY,
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE role_permissions (
    role_code       VARCHAR(50) NOT NULL REFERENCES roles(code) ON DELETE CASCADE,
    permission_code VARCHAR(80) NOT NULL REFERENCES permissions(code) ON DELETE CASCADE,
    PRIMARY KEY (role_code, permission_code)
);
CREATE TABLE user_roles (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_code   VARCHAR(50) NOT NULL REFERENCES roles(code),
    scope_type  scope_type NOT NULL,
    scope_id    UUID,                                  -- org or project id; NULL for global
    granted_by  UUID REFERENCES users(id),
    valid_from  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    valid_to    TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK ((scope_type = 'global') = (scope_id IS NULL))
);
CREATE UNIQUE INDEX uq_user_role_scope ON user_roles(user_id, role_code, scope_type, COALESCE(scope_id, '00000000-0000-0000-0000-000000000000'));

CREATE TABLE refresh_tokens (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    family_id   UUID NOT NULL,                          -- rotation family (reuse detection)
    token_hash  CHAR(64) NOT NULL UNIQUE,               -- SHA-256 hex; raw token never stored
    expires_at  TIMESTAMPTZ NOT NULL,
    used_at     TIMESTAMPTZ,
    revoked_at  TIMESTAMPTZ,
    ip          INET,
    user_agent  VARCHAR(255),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_refresh_user ON refresh_tokens(user_id) WHERE revoked_at IS NULL;

-- =====================================================================
-- CATALOG: products, projects, components, environments
-- =====================================================================
CREATE TABLE products (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    key         VARCHAR(10) NOT NULL UNIQUE CHECK (key ~ '^[A-Z][A-Z0-9]{1,9}$'),
    name        VARCHAR(255) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE projects (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),   -- owning (internal) org
    product_id      UUID REFERENCES products(id),
    key             VARCHAR(10) NOT NULL UNIQUE CHECK (key ~ '^[A-Z][A-Z0-9]{1,9}$'),
    name            VARCHAR(255) NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER projects_touch BEFORE UPDATE ON projects FOR EACH ROW EXECUTE FUNCTION trg_touch_updated_at();
-- Which customer tenants may submit/see tickets in a project.
CREATE TABLE project_customers (
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id, organization_id)
);
CREATE INDEX idx_project_customers_org ON project_customers(organization_id);
CREATE TABLE components (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(255) NOT NULL,
    is_customer_visible BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (project_id, name)
);
CREATE TABLE environments (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(100) NOT NULL,
    kind        env_kind NOT NULL,
    UNIQUE (project_id, name)
);

-- Display-key allocation (F-05): one counter per (organization, prefix).
CREATE TABLE key_counters (
    organization_id UUID NOT NULL REFERENCES organizations(id),
    prefix          VARCHAR(10) NOT NULL,
    next_value      BIGINT NOT NULL DEFAULT 1,
    PRIMARY KEY (organization_id, prefix)
);

-- =====================================================================
-- SLA calendars & policies (Module 2 / SLA-01..03)
-- =====================================================================
CREATE TABLE business_calendars (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(100) NOT NULL UNIQUE,
    timezone      VARCHAR(64) NOT NULL,
    -- {"mon":[["09:00","17:00"]], ..., "sat":[], "sun":[]}
    working_hours JSONB NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE calendar_holidays (
    calendar_id UUID NOT NULL REFERENCES business_calendars(id) ON DELETE CASCADE,
    day         DATE NOT NULL,
    name        VARCHAR(100) NOT NULL,
    PRIMARY KEY (calendar_id, day)
);
ALTER TABLE organizations ADD CONSTRAINT fk_org_calendar
    FOREIGN KEY (business_calendar_id) REFERENCES business_calendars(id);

CREATE TABLE sla_policies (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                    VARCHAR(100) NOT NULL,
    tenant_tier             VARCHAR(50) NOT NULL,
    priority                priority_level NOT NULL,
    component_id            UUID REFERENCES components(id),     -- NULL = any component
    first_response_minutes  INT NOT NULL CHECK (first_response_minutes > 0),
    resolution_minutes      INT NOT NULL CHECK (resolution_minutes > 0),
    calendar_id             UUID REFERENCES business_calendars(id),  -- NULL = 24x7
    is_active               BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE UNIQUE INDEX uq_sla_policy ON sla_policies(tenant_tier, priority, COALESCE(component_id, '00000000-0000-0000-0000-000000000000')) WHERE is_active;

-- =====================================================================
-- WORK ITEMS (spec "tickets") — Modules 1, 2, 5
-- =====================================================================
CREATE TABLE releases (                       -- declared early; tickets reference fix release
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id),
    version         VARCHAR(50) NOT NULL,
    name            VARCHAR(255) NOT NULL DEFAULT '',
    status          release_status NOT NULL DEFAULT 'planning',
    release_branch  VARCHAR(255),
    target_date     DATE,
    released_at     TIMESTAMPTZ,
    notes_public    TEXT NOT NULL DEFAULT '',
    notes_internal  TEXT NOT NULL DEFAULT '',
    created_by      UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, version)
);
CREATE TRIGGER releases_touch BEFORE UPDATE ON releases FOR EACH ROW EXECUTE FUNCTION trg_touch_updated_at();

CREATE TABLE sprints (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(100) NOT NULL,
    goal        TEXT NOT NULL DEFAULT '',
    starts_on   DATE NOT NULL,
    ends_on     DATE NOT NULL CHECK (ends_on >= starts_on),
    state       VARCHAR(20) NOT NULL DEFAULT 'planned' CHECK (state IN ('planned','active','completed')),
    UNIQUE (project_id, name)
);
CREATE UNIQUE INDEX uq_one_active_sprint ON sprints(project_id) WHERE state = 'active';

CREATE TABLE tickets (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    key                 VARCHAR(30) NOT NULL UNIQUE,
    organization_id     UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,  -- tenant
    project_id          UUID NOT NULL REFERENCES projects(id),
    parent_id           UUID REFERENCES tickets(id),                 -- DEV-02 hierarchy
    reporter_id         UUID NOT NULL REFERENCES users(id),
    assignee_id         UUID REFERENCES users(id),
    component_id        UUID REFERENCES components(id),
    type                work_item_type NOT NULL DEFAULT 'request',
    status              work_item_status NOT NULL DEFAULT 'new',
    severity            severity_level,                              -- F-03: NULL until triage
    priority            priority_level,
    title               VARCHAR(255) NOT NULL CHECK (length(trim(title)) > 0),
    description         TEXT NOT NULL DEFAULT '',
    environment_details TEXT NOT NULL DEFAULT '',
    business_impact     TEXT NOT NULL DEFAULT '',
    -- Analysis / governance
    arch_risk_score     INT NOT NULL DEFAULT 0 CHECK (arch_risk_score BETWEEN 0 AND 100),
    is_breaking_change  BOOLEAN NOT NULL DEFAULT FALSE,
    story_points        NUMERIC(6,1) CHECK (story_points >= 0),
    sprint_id           UUID REFERENCES sprints(id),
    -- Resolution
    resolution_code     VARCHAR(50),
    fix_version         VARCHAR(50),
    fix_release_id      UUID REFERENCES releases(id),
    target_environment_id UUID REFERENCES environments(id),
    customer_resolution_summary TEXT NOT NULL DEFAULT '',       -- PUBLIC
    status_reason       TEXT,                                    -- last transition reason (internal)
    blocked_reason_code VARCHAR(50),
    canonical_ticket_id UUID REFERENCES tickets(id),             -- duplicate of
    -- Lifecycle timestamps
    first_responded_at  TIMESTAMPTZ,
    resolved_at         TIMESTAMPTZ,
    closed_at           TIMESTAMPTZ,
    sla_due_at          TIMESTAMPTZ,                             -- nearest running SLA target (denormalised)
    version             INT NOT NULL DEFAULT 1,                  -- optimistic lock
    search_vector       TSVECTOR GENERATED ALWAYS AS (
        setweight(to_tsvector('english', coalesce(key, '') || ' ' || coalesce(title, '')), 'A') ||
        setweight(to_tsvector('english', coalesce(description, '')), 'B')) STORED,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (status <> 'duplicate' OR canonical_ticket_id IS NOT NULL),
    CHECK (canonical_ticket_id IS NULL OR canonical_ticket_id <> id),
    CHECK (parent_id IS NULL OR parent_id <> id)
);
CREATE INDEX idx_tickets_org_id      ON tickets(organization_id);
CREATE INDEX idx_tickets_org_status  ON tickets(organization_id, status);
CREATE INDEX idx_tickets_project     ON tickets(project_id, status);
CREATE INDEX idx_tickets_assignee    ON tickets(assignee_id) WHERE assignee_id IS NOT NULL;
CREATE INDEX idx_tickets_parent      ON tickets(parent_id) WHERE parent_id IS NOT NULL;
CREATE INDEX idx_tickets_sprint      ON tickets(sprint_id) WHERE sprint_id IS NOT NULL;
CREATE INDEX idx_tickets_sla_due     ON tickets(sla_due_at) WHERE status NOT IN ('closed','released','rejected','duplicate');
CREATE INDEX idx_tickets_created     ON tickets(organization_id, created_at DESC);
CREATE INDEX idx_tickets_search      ON tickets USING GIN(search_vector);
CREATE INDEX idx_tickets_title_trgm  ON tickets USING GIN(title gin_trgm_ops);       -- TRI-03 duplicates
CREATE TRIGGER tickets_touch BEFORE UPDATE ON tickets FOR EACH ROW EXECUTE FUNCTION trg_touch_updated_at();
CREATE TRIGGER tickets_tenant_immutable BEFORE UPDATE ON tickets FOR EACH ROW EXECUTE FUNCTION trg_tenant_immutable();

-- Parent/child and duplicate links must stay within a tenant, or point at
-- an INTERNAL-org item (customer request -> internal epic, REQ-03).
CREATE FUNCTION trg_ticket_refs_same_tenant() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE ref_org UUID; ref_kind org_kind;
BEGIN
  IF NEW.canonical_ticket_id IS NOT NULL THEN
    SELECT organization_id INTO ref_org FROM tickets WHERE id = NEW.canonical_ticket_id;
    IF ref_org IS DISTINCT FROM NEW.organization_id THEN
      RAISE EXCEPTION 'duplicate canonical ticket must belong to the same tenant' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF NEW.parent_id IS NOT NULL THEN
    SELECT t.organization_id, o.kind INTO ref_org, ref_kind
      FROM tickets t JOIN organizations o ON o.id = t.organization_id WHERE t.id = NEW.parent_id;
    IF ref_org IS DISTINCT FROM NEW.organization_id AND ref_kind <> 'internal' THEN
      RAISE EXCEPTION 'parent ticket must be same tenant or internal' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER tickets_refs_same_tenant BEFORE INSERT OR UPDATE OF canonical_ticket_id, parent_id
    ON tickets FOR EACH ROW EXECUTE FUNCTION trg_ticket_refs_same_tenant();

-- Composite unique so children can FK (ticket_id, organization_id): a child
-- row can never carry a tenant different from its parent ticket.
ALTER TABLE tickets ADD CONSTRAINT uq_ticket_tenant UNIQUE (id, organization_id);

CREATE TABLE ticket_comments (               -- COM-01: public comments + internal notes
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id       UUID NOT NULL,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    author_id       UUID NOT NULL REFERENCES users(id),
    content         TEXT NOT NULL CHECK (length(trim(content)) > 0),
    is_internal     BOOLEAN NOT NULL DEFAULT TRUE,     -- default-safe: internal unless stated
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    edited_at       TIMESTAMPTZ,
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);
CREATE INDEX idx_comments_ticket_vis ON ticket_comments(ticket_id, is_internal, created_at);

CREATE TABLE ticket_attachments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id       UUID NOT NULL,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    comment_id      UUID REFERENCES ticket_comments(id) ON DELETE SET NULL,
    uploader_id     UUID NOT NULL REFERENCES users(id),
    file_name       VARCHAR(255) NOT NULL,
    content_type    VARCHAR(127) NOT NULL,
    size_bytes      BIGINT NOT NULL CHECK (size_bytes >= 0),
    sha256          CHAR(64) NOT NULL,
    storage_key     VARCHAR(255) NOT NULL UNIQUE,     -- random UUID path, never the filename
    is_internal     BOOLEAN NOT NULL DEFAULT TRUE,
    scan_status     scan_status NOT NULL DEFAULT 'pending',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);
CREATE INDEX idx_attachments_ticket ON ticket_attachments(ticket_id, is_internal);

CREATE TABLE ticket_links (                  -- REQ-03 dependency graph (internal only)
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id   UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    target_id   UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    link_type   link_type NOT NULL,
    created_by  UUID NOT NULL REFERENCES users(id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (source_id, target_id, link_type),
    CHECK (source_id <> target_id)
);
CREATE INDEX idx_links_target ON ticket_links(target_id);

CREATE TABLE ticket_watchers (
    ticket_id       UUID NOT NULL,
    organization_id UUID NOT NULL,
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (ticket_id, user_id),
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);

CREATE TABLE ticket_transitions (            -- WF history (lifecycle trail)
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id       UUID NOT NULL,
    organization_id UUID NOT NULL,
    from_status     work_item_status,
    to_status       work_item_status NOT NULL,
    actor_id        UUID NOT NULL REFERENCES users(id),
    reason          TEXT,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);
CREATE INDEX idx_transitions_ticket ON ticket_transitions(ticket_id, created_at);

-- =====================================================================
-- MODULE 3: Requirements & Architecture (REQ-01..05)
-- =====================================================================
CREATE TABLE requirement_specs (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id               UUID NOT NULL UNIQUE REFERENCES tickets(id) ON DELETE CASCADE,
    author_id               UUID NOT NULL REFERENCES users(id),
    technical_spec          TEXT NOT NULL DEFAULT '',
    affected_services       TEXT[] NOT NULL DEFAULT '{}',
    schema_change           BOOLEAN NOT NULL DEFAULT FALSE,
    api_breaking_change     BOOLEAN NOT NULL DEFAULT FALSE,
    security_impact         security_impact NOT NULL DEFAULT 'none',
    new_third_party_deps    INT NOT NULL DEFAULT 0 CHECK (new_third_party_deps >= 0),
    risk_score              INT NOT NULL DEFAULT 0 CHECK (risk_score BETWEEN 0 AND 100),
    rollback_plan           TEXT NOT NULL DEFAULT '',
    deployment_window_start TIMESTAMPTZ,
    deployment_window_end   TIMESTAMPTZ,
    is_complete             BOOLEAN NOT NULL DEFAULT FALSE,
    version                 INT NOT NULL DEFAULT 1,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (deployment_window_end IS NULL OR deployment_window_end > deployment_window_start)
);
CREATE TRIGGER reqspec_touch BEFORE UPDATE ON requirement_specs FOR EACH ROW EXECUTE FUNCTION trg_touch_updated_at();

CREATE TABLE effort_estimates (
    ticket_id   UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    discipline  estimate_discipline NOT NULL,
    hours       NUMERIC(8,2) NOT NULL DEFAULT 0 CHECK (hours >= 0),
    points      NUMERIC(6,1) NOT NULL DEFAULT 0 CHECK (points >= 0),
    estimated_by UUID NOT NULL REFERENCES users(id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (ticket_id, discipline)
);

-- =====================================================================
-- MODULE 4: Change Control Board (CCB-01..06)
-- =====================================================================
CREATE TABLE freeze_windows (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    environment_id  UUID REFERENCES environments(id),     -- NULL = all environments
    name            VARCHAR(100) NOT NULL,
    reason          TEXT NOT NULL DEFAULT '',
    starts_at       TIMESTAMPTZ NOT NULL,
    ends_at         TIMESTAMPTZ NOT NULL CHECK (ends_at > starts_at),
    created_by      UUID NOT NULL REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_freeze_range ON freeze_windows USING GIST (tstzrange(starts_at, ends_at));

CREATE TABLE ccb_reviews (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id           UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    status              ccb_status NOT NULL DEFAULT 'open',
    threshold           ccb_threshold NOT NULL DEFAULT 'simple_majority',
    required_voters     INT NOT NULL DEFAULT 3 CHECK (required_voters >= 1),
    is_emergency        BOOLEAN NOT NULL DEFAULT FALSE,     -- CCB-05 fast track
    target_environment_id UUID REFERENCES environments(id),
    scheduled_deploy_at TIMESTAMPTZ,
    conditions          TEXT NOT NULL DEFAULT '',
    opened_by           UUID NOT NULL REFERENCES users(id),
    opened_at           TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    decided_at          TIMESTAMPTZ
);
CREATE UNIQUE INDEX uq_ccb_one_open ON ccb_reviews(ticket_id) WHERE status = 'open';

CREATE TABLE ccb_votes (                     -- immutable (CCB-04)
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id   UUID NOT NULL REFERENCES ccb_reviews(id) ON DELETE RESTRICT,
    voter_id    UUID NOT NULL REFERENCES users(id),
    voter_role  VARCHAR(50) NOT NULL,
    decision    ccb_decision NOT NULL,
    comment     TEXT NOT NULL DEFAULT '',
    conditions  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (review_id, voter_id),
    CHECK (decision = 'approve' OR length(trim(comment)) > 0)       -- CCB-02
);

-- =====================================================================
-- MODULE 5: Agile development & SCM integration (DEV-01..06)
-- =====================================================================
CREATE TABLE boards (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name        VARCHAR(100) NOT NULL,
    kind        VARCHAR(10) NOT NULL CHECK (kind IN ('scrum','kanban')),
    -- [{"name":"To do","statuses":["assigned"]}, ...]  statuses must be FSM states (DEV-01)
    columns     JSONB NOT NULL,
    UNIQUE (project_id, name)
);
CREATE TABLE scm_repositories (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    provider        scm_provider NOT NULL,
    full_name       VARCHAR(255) NOT NULL,
    default_branch  VARCHAR(100) NOT NULL DEFAULT 'main',
    webhook_secret  TEXT NOT NULL,                -- encrypted at rest by the app (Fernet-style)
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (provider, full_name)
);
CREATE TABLE scm_links (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id       UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    repository_id   UUID REFERENCES scm_repositories(id),
    kind            scm_link_kind NOT NULL,
    external_id     VARCHAR(255) NOT NULL,          -- SHA, branch name, PR number
    url             VARCHAR(1024) NOT NULL DEFAULT '',
    title           VARCHAR(500) NOT NULL DEFAULT '',
    state           VARCHAR(30),                    -- open/merged/closed
    target_branch   VARCHAR(255),
    ci_status       VARCHAR(30),                    -- success/failure/pending
    merged_at       TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (ticket_id, kind, repository_id, external_id)
);
CREATE INDEX idx_scm_links_ticket ON scm_links(ticket_id, kind);
CREATE TABLE inbound_webhook_deliveries (       -- idempotency + forensic log
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source          VARCHAR(30) NOT NULL,           -- github/gitlab/gitea/ci/deploy
    delivery_id     VARCHAR(255) NOT NULL,
    event           VARCHAR(100) NOT NULL,
    signature_valid BOOLEAN NOT NULL,
    payload         JSONB NOT NULL,
    received_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    processed_at    TIMESTAMPTZ,
    error           TEXT,
    UNIQUE (source, delivery_id)
);

-- =====================================================================
-- MODULE 6a: QA (QA-01..08)
-- =====================================================================
CREATE TABLE test_suites (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id    UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name          VARCHAR(255) NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    is_regression BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (project_id, name)
);
CREATE TABLE test_cases (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    suite_id        UUID REFERENCES test_suites(id) ON DELETE SET NULL,
    key             VARCHAR(30) NOT NULL UNIQUE,
    title           VARCHAR(255) NOT NULL,
    preconditions   TEXT NOT NULL DEFAULT '',
    steps           JSONB NOT NULL DEFAULT '[]'::jsonb,   -- [{"action":..,"expected":..}]
    input_data      JSONB NOT NULL DEFAULT '{}'::jsonb,
    expected_result TEXT NOT NULL DEFAULT '',
    automation_ref  VARCHAR(500),                         -- JUnit classname.name / Cucumber id (QA-04)
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    version         INT NOT NULL DEFAULT 1,
    created_by      UUID NOT NULL REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX uq_test_automation_ref ON test_cases(project_id, automation_ref) WHERE automation_ref IS NOT NULL;
CREATE TABLE test_case_links (               -- QA-02 bi-directional traceability
    test_case_id UUID NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
    ticket_id    UUID NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    PRIMARY KEY (test_case_id, ticket_id)
);
CREATE INDEX idx_tcl_ticket ON test_case_links(ticket_id);

CREATE TABLE builds (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id),
    version         VARCHAR(100) NOT NULL,
    git_sha         CHAR(40) NOT NULL,
    image_digest    VARCHAR(100),                  -- sha256:...
    ci_url          VARCHAR(1024),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, version)
);
CREATE TABLE test_runs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID NOT NULL REFERENCES projects(id),
    build_id        UUID REFERENCES builds(id),
    environment_id  UUID REFERENCES environments(id),
    name            VARCHAR(255) NOT NULL,
    source          test_run_source NOT NULL DEFAULT 'manual',
    executed_by     UUID REFERENCES users(id),
    started_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    completed_at    TIMESTAMPTZ
);
CREATE TABLE test_results (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id          UUID NOT NULL REFERENCES test_runs(id) ON DELETE CASCADE,
    test_case_id    UUID NOT NULL REFERENCES test_cases(id),
    test_case_version INT NOT NULL,
    ticket_id       UUID REFERENCES tickets(id),    -- item being verified (QA-06 gate)
    outcome         test_outcome NOT NULL,
    evidence        TEXT NOT NULL DEFAULT '',
    log_excerpt     TEXT NOT NULL DEFAULT '',
    duration_ms     INT,
    defect_ticket_id UUID REFERENCES tickets(id),   -- QA-05 auto-created defect
    executed_by     UUID REFERENCES users(id),
    executed_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, test_case_id)
);
CREATE INDEX idx_results_ticket ON test_results(ticket_id, outcome) WHERE ticket_id IS NOT NULL;

-- =====================================================================
-- MODULE 6b: Release management (REL-01..05)
-- =====================================================================
CREATE TABLE release_items (
    release_id  UUID NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
    ticket_id   UUID NOT NULL REFERENCES tickets(id) ON DELETE RESTRICT,
    added_by    UUID NOT NULL REFERENCES users(id),
    added_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (release_id, ticket_id)
);
CREATE INDEX idx_release_items_ticket ON release_items(ticket_id);
CREATE TABLE deployments (                   -- REL-04/05 immutable archive
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    release_id      UUID NOT NULL REFERENCES releases(id),
    environment_id  UUID NOT NULL REFERENCES environments(id),
    build_id        UUID NOT NULL REFERENCES builds(id),
    git_sha         CHAR(40) NOT NULL,
    image_digest    VARCHAR(100),
    test_run_ids    UUID[] NOT NULL DEFAULT '{}',
    manifest        JSONB NOT NULL,              -- frozen scope snapshot
    manifest_sha256 CHAR(64) NOT NULL,
    deployed_by     UUID REFERENCES users(id),
    external_ref    VARCHAR(255),
    deployed_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- =====================================================================
-- SLA clocks & escalations (SLA-01..03, TRI-05)
-- =====================================================================
CREATE TABLE sla_clocks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id           UUID NOT NULL,
    organization_id     UUID NOT NULL,
    policy_id           UUID NOT NULL REFERENCES sla_policies(id),
    kind                sla_clock_kind NOT NULL,
    status              sla_clock_status NOT NULL DEFAULT 'running',
    target_business_seconds BIGINT NOT NULL,
    started_at          TIMESTAMPTZ NOT NULL,
    due_at              TIMESTAMPTZ NOT NULL,       -- recomputed on resume
    paused_at           TIMESTAMPTZ,
    stopped_at          TIMESTAMPTZ,
    breached_at         TIMESTAMPTZ,
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE,
    UNIQUE (ticket_id, kind)
);
CREATE INDEX idx_sla_clocks_due ON sla_clocks(due_at) WHERE status IN ('running', 'breached_running');
CREATE TABLE sla_pauses (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    clock_id    UUID NOT NULL REFERENCES sla_clocks(id) ON DELETE CASCADE,
    paused_at   TIMESTAMPTZ NOT NULL,
    resumed_at  TIMESTAMPTZ,
    reason      VARCHAR(50) NOT NULL
);
CREATE TABLE sla_escalations (               -- idempotent: one row per (clock, threshold)
    clock_id      UUID NOT NULL REFERENCES sla_clocks(id) ON DELETE CASCADE,
    threshold_pct INT NOT NULL CHECK (threshold_pct IN (50, 75, 100)),
    fired_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (clock_id, threshold_pct)
);

-- =====================================================================
-- Notifications & outbox (NOT-01..02)
-- =====================================================================
CREATE TABLE outbox_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type      VARCHAR(100) NOT NULL,
    aggregate_type  VARCHAR(50) NOT NULL,
    aggregate_id    UUID NOT NULL,
    organization_id UUID,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,   -- IDs only; content re-read with audience scoping
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    available_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    dispatched_at   TIMESTAMPTZ,
    attempts        INT NOT NULL DEFAULT 0,
    last_error      TEXT
);
CREATE INDEX idx_outbox_pending ON outbox_events(available_at) WHERE dispatched_at IS NULL;
CREATE TABLE notifications (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id        UUID NOT NULL REFERENCES outbox_events(id),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL,
    channel         notify_channel NOT NULL,
    subject         VARCHAR(255) NOT NULL,
    body            TEXT NOT NULL,
    status          delivery_status NOT NULL DEFAULT 'pending',
    attempts        INT NOT NULL DEFAULT 0,
    read_at         TIMESTAMPTZ,
    sent_at         TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (event_id, user_id, channel)                    -- dedupe / idempotency
);
CREATE INDEX idx_notifications_user ON notifications(user_id, created_at DESC);
CREATE TABLE webhook_subscriptions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID REFERENCES organizations(id),     -- NULL = platform-level (staff)
    url             VARCHAR(1024) NOT NULL CHECK (url ~ '^https://'),
    secret          TEXT NOT NULL,
    events          TEXT[] NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_by      UUID NOT NULL REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- =====================================================================
-- Reporting (REP-03)
-- =====================================================================
CREATE TABLE saved_searches (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id        UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name            VARCHAR(100) NOT NULL,
    query           JSONB NOT NULL,
    is_shared       BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (owner_id, name)
);

-- =====================================================================
-- Configuration
-- =====================================================================
CREATE TABLE system_settings (
    key         VARCHAR(100) PRIMARY KEY,
    value       JSONB NOT NULL,
    updated_by  UUID REFERENCES users(id),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- =====================================================================
-- AUDIT (SEC-07, CCB-04) — append-only + tamper-evident (F-07)
-- =====================================================================
CREATE TABLE audit_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    seq             BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    actor_id        UUID,                       -- NULL for system jobs
    actor_kind      VARCHAR(20) NOT NULL,
    organization_id UUID,                       -- tenant of the affected entity (NULL = platform)
    action          VARCHAR(100) NOT NULL,
    entity_type     VARCHAR(50) NOT NULL,
    entity_id       UUID,
    before_state    JSONB,
    after_state     JSONB,
    correlation_id  VARCHAR(64),
    ip              INET,
    prev_hash       CHAR(64) NOT NULL,
    row_hash        CHAR(64) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX idx_audit_entity ON audit_logs(entity_type, entity_id, created_at);
CREATE INDEX idx_audit_org_time ON audit_logs(organization_id, created_at DESC);

-- Hash chain computed in the DB so no caller can forge it. Serialised by an
-- advisory transaction lock: audit writes are low-volume relative to reads.
CREATE FUNCTION trg_audit_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last_hash CHAR(64);
BEGIN
  PERFORM pg_advisory_xact_lock(7262021);
  SELECT row_hash INTO last_hash FROM audit_logs ORDER BY seq DESC LIMIT 1;
  NEW.prev_hash := COALESCE(last_hash, repeat('0', 64));
  NEW.row_hash := encode(sha256(convert_to(
      NEW.prev_hash || '|' || NEW.id::text || '|' || COALESCE(NEW.actor_id::text,'') || '|' ||
      COALESCE(NEW.organization_id::text,'') || '|' || NEW.action || '|' || NEW.entity_type || '|' ||
      COALESCE(NEW.entity_id::text,'') || '|' || COALESCE(NEW.before_state::text,'') || '|' ||
      COALESCE(NEW.after_state::text,'') || '|' || to_char(NEW.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'),
      'UTF8')), 'hex');
  RETURN NEW;
END $$;
CREATE TRIGGER audit_chain BEFORE INSERT ON audit_logs FOR EACH ROW EXECUTE FUNCTION trg_audit_chain();

CREATE FUNCTION trg_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION trg_append_only();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION trg_append_only();
CREATE TRIGGER ccb_votes_append_only BEFORE UPDATE OR DELETE ON ccb_votes
    FOR EACH ROW EXECUTE FUNCTION trg_append_only();
CREATE TRIGGER deployments_append_only BEFORE UPDATE OR DELETE ON deployments
    FOR EACH ROW EXECUTE FUNCTION trg_append_only();
CREATE TRIGGER transitions_append_only BEFORE UPDATE ON ticket_transitions
    FOR EACH ROW EXECUTE FUNCTION trg_append_only();
