#!/usr/bin/env bash
# CSLMS restore into a CLEAN stack (NFR-04 / §9.3 item 4). Measures RTO.
# Usage: deploy/scripts/restore.sh <backup-dir> [compose-project] [env-file]
set -euo pipefail
B="$1"; P="${2:-cslms-restore}"; ENVF="${3:-deploy/.env}"
C="docker compose -p $P --env-file $ENVF -f $(dirname "$0")/../docker-compose.yml"
START=$(date +%s)
( cd "$B" && sha256sum -c SHA256SUMS )                                   # integrity of the backup set
$C up -d db valkey
until $C exec -T db pg_isready -U postgres -d cslms >/dev/null 2>&1; do sleep 1; done
$C exec -T db pg_restore -U postgres -d cslms --no-owner --no-comments --role=cslms_owner --exit-on-error < "$B/cslms.dump"
$C exec -T db psql -U postgres -d cslms -qc "GRANT USAGE ON SCHEMA public, cslms_sec TO cslms_app;
  GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO cslms_app;
  REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs, ccb_votes, deployments FROM cslms_app;
  REVOKE UPDATE, DELETE ON ticket_transitions FROM cslms_app;
  REVOKE INSERT, UPDATE, DELETE ON roles, permissions, role_permissions FROM cslms_app;
  GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA cslms_sec TO cslms_app;"
$C up -d --no-deps migrate && $C up -d api worker web
until $C exec -T api python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz/readiness')" 2>/dev/null; do sleep 2; done
$C exec -T api sh -c 'cd /app/var && tar -xz' < "$B/storage.tgz"
$C exec -T api python -m app.cli verify-audit
NOW=$($C exec -T api python -m app.cli audit-anchor)
"${PYTHON:-python3}" - "$B/audit-anchor.json" "$NOW" <<'PY'
import json, sys
before = json.load(open(sys.argv[1])); now = json.loads(sys.argv[2])
assert now["last_seq"] >= before["last_seq"], "audit trail shorter than the anchor"
print("audit anchor:", "OK" if now["last_seq"] >= before["last_seq"] else "MISMATCH", before["last_hash"][:16])
PY
echo "RTO: $(( $(date +%s) - START )) s"
