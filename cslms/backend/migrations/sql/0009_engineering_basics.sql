-- Phase 6: engineering basics — labels, backlog ranking, time logging.

-- Labels: a small, internal-only set of tags per work item (never projected to customers).
ALTER TABLE tickets ADD COLUMN labels TEXT[] NOT NULL DEFAULT '{}'
    CHECK (cardinality(labels) <= 20);
CREATE INDEX idx_tickets_labels ON tickets USING GIN (labels);

-- Backlog order within a project (lower = higher in the backlog). NULL = unranked (sorted last).
ALTER TABLE tickets ADD COLUMN backlog_rank DOUBLE PRECISION;
CREATE INDEX idx_tickets_backlog ON tickets (project_id, backlog_rank) WHERE sprint_id IS NULL;

-- Work logs: time spent on an item. Staff-only, tenant-scoped like internal notes.
CREATE TABLE work_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_id       UUID NOT NULL,
    organization_id UUID NOT NULL,
    user_id         UUID NOT NULL REFERENCES users(id),
    work_date       DATE NOT NULL,
    minutes         INT NOT NULL CHECK (minutes BETWEEN 1 AND 1440),
    note            TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (ticket_id, organization_id) REFERENCES tickets(id, organization_id) ON DELETE CASCADE
);
CREATE INDEX idx_work_logs_ticket ON work_logs (ticket_id, work_date);
CREATE INDEX idx_work_logs_user ON work_logs (user_id, work_date);

ALTER TABLE work_logs ENABLE ROW LEVEL SECURITY;
CREATE POLICY work_logs_staff_only ON work_logs FOR ALL
    USING (cslms_sec.is_staff() AND cslms_sec.can_see_org(organization_id))
    WITH CHECK (cslms_sec.is_staff() AND cslms_sec.can_see_org(organization_id));

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT SELECT, INSERT, DELETE ON work_logs TO cslms_app;
  END IF;
END $$;
