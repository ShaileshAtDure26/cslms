-- =====================================================================
-- CSLMS 0007 — Audit chain sealed asynchronously (removes global write lock)
--
-- Load testing showed every write transaction queueing on the single advisory
-- lock that the BEFORE INSERT chain trigger held until commit. Now:
--   * INSERT is lock-free; hash columns start NULL (callers cannot set them).
--   * cslms_sec.seal_audit(n) — SECURITY DEFINER, single sealer (advisory lock)
--     — assigns chain_pos, prev_hash, row_hash in insertion order. The worker
--     calls it every cycle, so rows are sealed within seconds.
--   * Append-only still holds: the app role has no UPDATE privilege, and the
--     trigger permits exactly one UPDATE per row: filling the hash columns of an
--     unsealed row, inside the sealer. Anything else raises.
-- Chain order is chain_pos (seal order), so late-committing rows are simply
-- sealed later — no gaps, no reordering of already-sealed history.
-- =====================================================================

ALTER TABLE audit_logs ALTER COLUMN prev_hash DROP NOT NULL;
ALTER TABLE audit_logs ALTER COLUMN row_hash DROP NOT NULL;
ALTER TABLE audit_logs ADD COLUMN chain_pos BIGINT UNIQUE;

-- Existing history: the old trigger chained rows in LOCK-ACQUISITION order, which differs from seq
-- whenever writes were concurrent (seq is assigned before the trigger takes the lock). Recover the true
-- order by following prev_hash links from genesis. Rows not reachable from genesis keep their original
-- hashes and are placed after the linked chain, so a genuine break still fails verification (never re-hashed).
ALTER TABLE audit_logs DISABLE TRIGGER audit_append_only;
DO $$
DECLARE cur text := repeat('0', 64); pos bigint := 0; nxt uuid; nxt_hash text; leftovers int;
BEGIN
  CREATE TEMP TABLE _legacy ON COMMIT DROP AS
    SELECT id, seq, prev_hash, row_hash FROM audit_logs WHERE row_hash IS NOT NULL;
  CREATE INDEX ON _legacy (prev_hash);
  LOOP
    SELECT id, row_hash INTO nxt, nxt_hash FROM _legacy WHERE prev_hash = cur ORDER BY seq LIMIT 1;
    EXIT WHEN nxt IS NULL;
    pos := pos + 1;
    UPDATE audit_logs SET chain_pos = pos WHERE id = nxt;
    DELETE FROM _legacy WHERE id = nxt;
    cur := nxt_hash;
  END LOOP;
  SELECT count(*) INTO leftovers FROM _legacy;
  IF leftovers > 0 THEN
    RAISE WARNING 'audit chain: % legacy rows are not linked from genesis; kept unchanged for verification',
                  leftovers;
    UPDATE audit_logs a SET chain_pos = pos + r.rn
      FROM (SELECT id, row_number() OVER (ORDER BY seq) AS rn FROM _legacy) r WHERE a.id = r.id;
  END IF;
END $$;
ALTER TABLE audit_logs ENABLE TRIGGER audit_append_only;

CREATE INDEX idx_audit_unsealed ON audit_logs(seq) WHERE chain_pos IS NULL;

DROP TRIGGER audit_chain ON audit_logs;
DROP FUNCTION trg_audit_chain();

CREATE FUNCTION trg_audit_unsealed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.prev_hash := NULL; NEW.row_hash := NULL; NEW.chain_pos := NULL;   -- never caller-supplied
  RETURN NEW;
END $$;
CREATE TRIGGER audit_unsealed BEFORE INSERT ON audit_logs FOR EACH ROW EXECUTE FUNCTION trg_audit_unsealed();

-- Audit-specific guard (the shared trg_append_only stays as-is for votes/deployments/transitions).
CREATE FUNCTION trg_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE'
     AND current_setting('cslms.sealing', true) = 'on'
     AND OLD.row_hash IS NULL AND OLD.chain_pos IS NULL
     AND NEW.row_hash IS NOT NULL AND NEW.chain_pos IS NOT NULL
     AND (NEW.id, NEW.seq, NEW.actor_id, NEW.actor_kind, NEW.organization_id, NEW.action, NEW.entity_type,
          NEW.entity_id, NEW.before_state::text, NEW.after_state::text, NEW.correlation_id, NEW.ip, NEW.created_at)
         IS NOT DISTINCT FROM
         (OLD.id, OLD.seq, OLD.actor_id, OLD.actor_kind, OLD.organization_id, OLD.action, OLD.entity_type,
          OLD.entity_id, OLD.before_state::text, OLD.after_state::text, OLD.correlation_id, OLD.ip, OLD.created_at)
  THEN
    RETURN NEW;                                   -- the single permitted transition: sealing
  END IF;
  RAISE EXCEPTION 'audit_logs is append-only' USING ERRCODE = 'insufficient_privilege';
END $$;
DROP TRIGGER audit_append_only ON audit_logs;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION trg_audit_append_only();

CREATE FUNCTION cslms_sec.audit_row_hash(prev text, r audit_logs) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT encode(sha256(convert_to(
      prev || '|' || r.id::text || '|' || COALESCE(r.actor_id::text,'') || '|' ||
      COALESCE(r.organization_id::text,'') || '|' || r.action || '|' || r.entity_type || '|' ||
      COALESCE(r.entity_id::text,'') || '|' || COALESCE(r.before_state::text,'') || '|' ||
      COALESCE(r.after_state::text,'') || '|' ||
      to_char(r.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'), 'UTF8')), 'hex')
$$;

CREATE FUNCTION cslms_sec.seal_audit(max_rows int DEFAULT 1000) RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  last_hash text; last_pos bigint; r audit_logs; n int := 0;
BEGIN
  IF NOT pg_try_advisory_xact_lock(7262021) THEN
    RETURN 0;                                     -- another sealer is running
  END IF;
  SELECT row_hash, chain_pos INTO last_hash, last_pos FROM audit_logs
   WHERE chain_pos IS NOT NULL ORDER BY chain_pos DESC LIMIT 1;
  last_hash := COALESCE(last_hash, repeat('0', 64));
  last_pos := COALESCE(last_pos, 0);
  PERFORM set_config('cslms.sealing', 'on', true);
  FOR r IN SELECT * FROM audit_logs WHERE chain_pos IS NULL ORDER BY seq LIMIT max_rows FOR UPDATE LOOP
    last_pos := last_pos + 1;
    UPDATE audit_logs SET prev_hash = last_hash, row_hash = cslms_sec.audit_row_hash(last_hash, r),
                          chain_pos = last_pos
     WHERE id = r.id
     RETURNING row_hash INTO last_hash;
    n := n + 1;
  END LOOP;
  PERFORM set_config('cslms.sealing', 'off', true);
  RETURN n;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cslms_app') THEN
    GRANT EXECUTE ON FUNCTION cslms_sec.seal_audit(int) TO cslms_app;
    GRANT EXECUTE ON FUNCTION cslms_sec.audit_row_hash(text, audit_logs) TO cslms_app;
  END IF;
END $$;
