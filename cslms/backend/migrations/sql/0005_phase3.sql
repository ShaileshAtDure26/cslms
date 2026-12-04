-- =====================================================================
-- CSLMS 0005 — Phase 3: SCM correlation, link tenancy guard
-- =====================================================================
ALTER TABLE scm_links ADD COLUMN head_sha CHAR(40);
ALTER TABLE scm_links ADD COLUMN source_branch VARCHAR(255);
CREATE INDEX idx_scm_links_head ON scm_links(repository_id, head_sha) WHERE head_sha IS NOT NULL;
CREATE INDEX idx_scm_links_branch ON scm_links(repository_id, source_branch) WHERE source_branch IS NOT NULL;

-- REQ-03 dependency graph: an edge may join two items of the same tenant, or a
-- tenant item and an INTERNAL item (customer request -> internal epic). Two
-- different customers can never be linked (Phase 0 D-010).
CREATE FUNCTION trg_link_tenancy() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE s_org UUID; t_org UUID; s_kind org_kind; t_kind org_kind;
BEGIN
  SELECT t.organization_id, o.kind INTO s_org, s_kind FROM tickets t JOIN organizations o ON o.id = t.organization_id
   WHERE t.id = NEW.source_id;
  SELECT t.organization_id, o.kind INTO t_org, t_kind FROM tickets t JOIN organizations o ON o.id = t.organization_id
   WHERE t.id = NEW.target_id;
  IF s_org <> t_org AND s_kind <> 'internal' AND t_kind <> 'internal' THEN
    RAISE EXCEPTION 'links between different customer organizations are not allowed'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER ticket_links_tenancy BEFORE INSERT OR UPDATE ON ticket_links
    FOR EACH ROW EXECUTE FUNCTION trg_link_tenancy();

-- CCB-05: an Engineering Director may cast a regular vote AND an emergency
-- sign-off on the same review; one of each per person.
ALTER TABLE ccb_votes DROP CONSTRAINT ccb_votes_review_id_voter_id_key;
CREATE UNIQUE INDEX uq_ccb_vote_kind ON ccb_votes (review_id, voter_id, (voter_role LIKE 'emergency:%'));
