#!/usr/bin/env bash
# Nightly database backup. Keeps 14 local copies; optionally uploads to Oracle Object Storage.
#
# Schedule with cron (crontab -e), e.g. 03:15 every night:
#   15 3 * * * /home/ubuntu/stockscreener/infra/oracle/backup.sh >> /home/ubuntu/backup.log 2>&1
#
# Upload is enabled when OCI_BUCKET is set in .env and the OCI CLI is configured.
set -euo pipefail

cd "$(dirname "$0")/../.."
set -a; source .env; set +a

KEEP_LOCAL=14
STAMP=$(date -u +%Y%m%d-%H%M)
FILE="stockscreener-${STAMP}.dump"
mkdir -p backups

echo "==> Dumping database to backups/${FILE}"
docker compose -f infra/docker-compose.yml --env-file .env exec -T db \
  pg_dump -U "${POSTGRES_USER:-stockscreener}" -d "${POSTGRES_DB:-stockscreener}" -Fc \
  > "backups/${FILE}"

echo "==> Removing local backups beyond the newest ${KEEP_LOCAL}"
ls -1t backups/stockscreener-*.dump | tail -n +$((KEEP_LOCAL + 1)) | xargs -r rm --

if [[ -n "${OCI_BUCKET:-}" ]] && command -v oci >/dev/null; then
  echo "==> Uploading to Object Storage bucket ${OCI_BUCKET}"
  oci os object put --bucket-name "${OCI_BUCKET}" --file "backups/${FILE}" \
    --name "db/${FILE}" --no-multipart --force >/dev/null
fi

echo "==> Backup complete: backups/${FILE}"
