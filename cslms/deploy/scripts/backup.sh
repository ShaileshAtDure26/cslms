#!/usr/bin/env bash
# CSLMS backup (NFR-04): logical DB dump + attachment store + audit anchor + checksums.
# Usage: deploy/scripts/backup.sh [compose-project] [env-file] [out-dir]
# Continuous WAL archiving (compose `walarchive` volume) gives the RPO; this is the restorable base.
set -euo pipefail
P="${1:-cslms}"; ENVF="${2:-deploy/.env}"; OUT="${3:-backups}"
C="docker compose -p $P --env-file $ENVF -f $(dirname "$0")/../docker-compose.yml"
TS="$(date -u +%Y%m%dT%H%M%SZ)"; DIR="$OUT/$TS"; mkdir -p "$DIR"
$C exec -T db psql -U postgres -d cslms -qAtc "SELECT pg_switch_wal()" >/dev/null       # flush current WAL to archive
$C exec -T db pg_dump -U postgres -d cslms -Fc -Z 6 > "$DIR/cslms.dump"
$C exec -T api sh -c 'cd /app/var && tar -cz storage' > "$DIR/storage.tgz"
$C exec -T api python -m app.cli audit-anchor > "$DIR/audit-anchor.json"
( cd "$DIR" && sha256sum cslms.dump storage.tgz audit-anchor.json > SHA256SUMS )
echo "Backup written to $DIR"; cat "$DIR/audit-anchor.json"
