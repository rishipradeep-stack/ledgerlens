#!/usr/bin/env bash
set -euo pipefail

DATABASE_URL="${DATABASE_URL:-postgresql://postgres:postgres@127.0.0.1:44322/postgres}"
BACKUP_DIR="${BACKUP_DIR:-$(cd "$(dirname "$0")/.." && pwd)/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/ledgerlens_${STAMP}.dump"

if command -v pg_dump >/dev/null 2>&1; then
  pg_dump --format=custom --compress=9 --no-owner --no-privileges --dbname="$DATABASE_URL" --file="$OUT_FILE"
else
  CONTAINER="$(docker ps --filter 'name=supabase_db_' --format '{{.Names}}' | head -n 1)"
  if [[ -z "$CONTAINER" ]]; then
    echo "Error: pg_dump not found and no supabase_db_* container is running." >&2
    exit 1
  fi
  docker exec "$CONTAINER" pg_dump -U postgres -d postgres --format=custom --compress=9 --no-owner --no-privileges > "$OUT_FILE"
fi

if [[ ! -s "$OUT_FILE" ]]; then
  echo "Error: backup file is empty: $OUT_FILE" >&2
  exit 1
fi

find "$BACKUP_DIR" -name 'ledgerlens_*.dump' -type f -mtime +"$RETENTION_DAYS" -delete
echo "Backup created: $OUT_FILE ($(wc -c < "$OUT_FILE") bytes)"
