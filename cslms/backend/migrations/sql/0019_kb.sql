-- =====================================================================
-- CSLMS 0019 — Phase 9.4: knowledge base
-- =====================================================================
-- array_to_string is only STABLE; tags are plain text, so an IMMUTABLE wrapper is safe for the generated column.
CREATE FUNCTION kb_tags_text(tags TEXT[]) RETURNS TEXT LANGUAGE sql IMMUTABLE PARALLEL SAFE
    AS $$ SELECT array_to_string(tags, ' ') $$;

CREATE TABLE kb_articles (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id      UUID REFERENCES projects(id) ON DELETE CASCADE,       -- NULL = all products
    title           VARCHAR(200) NOT NULL CHECK (length(trim(title)) > 0),
    body            TEXT NOT NULL DEFAULT '' CHECK (length(body) <= 100000),
    audience        VARCHAR(10) NOT NULL DEFAULT 'public' CHECK (audience IN ('public', 'internal')),
    status          VARCHAR(10) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
    tags            TEXT[] NOT NULL DEFAULT '{}',
    version         INT NOT NULL DEFAULT 1,
    views           INT NOT NULL DEFAULT 0,
    helpful_yes     INT NOT NULL DEFAULT 0,
    helpful_no      INT NOT NULL DEFAULT 0,
    created_by      UUID REFERENCES users(id),
    updated_by      UUID REFERENCES users(id),
    published_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    search_vector   TSVECTOR GENERATED ALWAYS AS (
        setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
        setweight(to_tsvector('english', kb_tags_text(tags)), 'B') ||
        setweight(to_tsvector('english', coalesce(body, '')), 'C')) STORED
);
CREATE INDEX idx_kb_search ON kb_articles USING GIN (search_vector);
CREATE INDEX idx_kb_title_trgm ON kb_articles USING GIN (title gin_trgm_ops);

-- Every saved version is kept (what were customers told, and when?).
CREATE TABLE kb_article_revisions (
    article_id  UUID NOT NULL REFERENCES kb_articles(id) ON DELETE CASCADE,
    version     INT NOT NULL,
    title       VARCHAR(200) NOT NULL,
    body        TEXT NOT NULL,
    status      VARCHAR(10) NOT NULL,
    audience    VARCHAR(10) NOT NULL,
    edited_by   UUID REFERENCES users(id),
    edited_at   TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (article_id, version)
);

CREATE TABLE kb_article_links (
    ticket_id       UUID NOT NULL,
    organization_id UUID NOT NULL,
    article_id      UUID NOT NULL REFERENCES kb_articles(id) ON DELETE CASCADE,
    linked_by       UUID REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (ticket_id, article_id),
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);

-- Customers: only published, customer-visible articles of products their organisation subscribes to.
ALTER TABLE kb_articles ENABLE ROW LEVEL SECURITY;
CREATE POLICY kb_articles_read ON kb_articles FOR SELECT USING (
    cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system'
    OR (status = 'published' AND audience = 'public' AND (project_id IS NULL OR EXISTS (
        SELECT 1 FROM project_customers pc WHERE pc.project_id = kb_articles.project_id
           AND cslms_sec.can_see_org(pc.organization_id)))));
CREATE POLICY kb_articles_write ON kb_articles FOR INSERT WITH CHECK (cslms_sec.is_staff());
CREATE POLICY kb_articles_update ON kb_articles FOR UPDATE
    USING (cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system')
    WITH CHECK (cslms_sec.is_staff() OR cslms_sec.principal_kind() = 'system');
ALTER TABLE kb_article_revisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY kb_revisions_staff ON kb_article_revisions FOR ALL
    USING (cslms_sec.is_staff()) WITH CHECK (cslms_sec.is_staff());
ALTER TABLE kb_article_links ENABLE ROW LEVEL SECURITY;
CREATE POLICY kb_links_tenant ON kb_article_links FOR SELECT USING (cslms_sec.can_see_org(organization_id));
CREATE POLICY kb_links_staff_write ON kb_article_links FOR ALL
    USING (cslms_sec.is_staff() AND cslms_sec.can_see_org(organization_id))
    WITH CHECK (cslms_sec.is_staff() AND cslms_sec.can_see_org(organization_id));

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, UPDATE ON kb_articles TO cslms_app;
    GRANT SELECT, INSERT ON kb_article_revisions TO cslms_app;
    GRANT SELECT, INSERT, DELETE ON kb_article_links TO cslms_app;
  END IF;
END $$;
