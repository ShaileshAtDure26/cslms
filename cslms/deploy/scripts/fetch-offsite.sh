#!/usr/bin/env bash
# Fetch a base backup (and the WAL archive) back from the off-host S3 bucket, verify checksums,
# then restore with restore.sh. Uses the same CSLMS_OFFSITE_* settings as the `offsite` service.
# Usage: deploy/scripts/fetch-offsite.sh <backup-timestamp|latest> [env-file] [out-dir]
set -euo pipefail
TS="${1:?backup timestamp (e.g. 20261121T094321Z) or 'latest'}"; ENVF="${2:-deploy/.env}"; OUT="${3:-restore-from-offsite}"
set -a; [ -f "$ENVF" ] && . "$ENVF"; set +a
BUCKET="${CSLMS_OFFSITE_BUCKET:-cslms-backups}"
NET="${CSLMS_DOCKER_NETWORK:-cslms_default}"
rc() {
  docker run --rm --network "$NET" -v "$(pwd)/$OUT:/out" \
    -e RCLONE_CONFIG_O_TYPE=s3 -e RCLONE_CONFIG_O_PROVIDER="${CSLMS_OFFSITE_PROVIDER:-Other}" \
    -e RCLONE_CONFIG_O_ENDPOINT="${CSLMS_OFFSITE_ENDPOINT:-http://objectstore:8333}" \
    -e RCLONE_CONFIG_O_REGION="${CSLMS_OFFSITE_REGION:-us-east-1}" \
    -e RCLONE_CONFIG_O_ACCESS_KEY_ID="${CSLMS_OFFSITE_ACCESS_KEY:-dev}" \
    -e RCLONE_CONFIG_O_SECRET_ACCESS_KEY="${CSLMS_OFFSITE_SECRET_KEY:-dev-secret}" \
    -e RCLONE_CONFIG_O_FORCE_PATH_STYLE=true rclone/rclone:1.68.2 "$@"
}
mkdir -p "$OUT"
if [ "$TS" = "latest" ]; then
  TS="$(rc lsf --dirs-only "o:$BUCKET/base" | sort | tail -1 | tr -d '/')"
fi
echo "Fetching base backup $TS and the WAL archive from s3://$BUCKET ..."
rc copy "o:$BUCKET/base/$TS" "/out/$TS"
rc copy "o:$BUCKET/wal" "/out/wal"
( cd "$OUT/$TS" && sha256sum -c SHA256SUMS )
echo "Verified. Restore with: deploy/scripts/restore.sh $OUT/$TS <target-project> <env-file>"
echo "WAL segments for point-in-time recovery: $OUT/wal ($(ls "$OUT/wal" | wc -l) files)"
