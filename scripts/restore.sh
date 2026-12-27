#!/usr/bin/env bash
# Restore a pg_dump custom-format backup and its attachments archive.
#
# A sibling attachments-<stamp>.tar.gz next to the dump is restored into
# ATTACHMENTS_DIR (default data/attachments) together with the database.
#
# Usage: ./scripts/restore.sh PATH/to/work-data-YYYYmmdd-HHMMSS.dump [--yes]
#        ./scripts/restore.sh DUMP [--docker|--host]
#
# The restore replaces database objects (and attachment files when the archive
# is present), so the app is stopped first in Docker mode. Matching .sha256
# files are verified when present.
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_common.sh
source scripts/_common.sh

mode="auto"
assume_yes=0
dump=""
pg_user="${PGUSER:-work}"
pg_database="${PGDATABASE:-work_data}"
attach_dir="${ATTACHMENTS_DIR:-data/attachments}"

usage() {
  cat <<'EOF'
Restore a custom-format pg_dump backup and its attachments archive.

  --docker     run pg_restore inside the db container
  --host       use pg_restore from the host with DATABASE_URL
  --yes        do not ask for confirmation (for automation)
  -h, --help   show this help

When attachments-<stamp>.tar.gz sits next to the dump, its files are restored
into ATTACHMENTS_DIR (default data/attachments).
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --docker) mode="docker"; shift ;;
    --host) mode="host"; shift ;;
    --yes|-y) assume_yes=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) die "unknown option: $1 (try --help)" ;;
    *) [[ -z "$dump" ]] || die "only one dump file may be given"; dump="$1"; shift ;;
  esac
done

[[ -n "$dump" ]] || { usage >&2; exit 1; }
[[ -f "$dump" ]] || die "backup not found: $dump"

if [[ -f "${dump}.sha256" ]] && command -v sha256sum >/dev/null 2>&1; then
  expected="$(awk '{print $1}' "${dump}.sha256")"
  actual="$(sha256sum "$dump" | awk '{print $1}')"
  [[ "$expected" == "$actual" ]] || die "checksum mismatch for $dump"
  note "Checksum verified."
fi

dump_dir="$(cd "$(dirname "$dump")" && pwd)"
dump_base="$(basename "$dump")"
stamp="${dump_base#work-data-}"
stamp="${stamp%.dump}"
attach_archive="${dump_dir}/attachments-${stamp}.tar.gz"
if [[ -f "$attach_archive" && -f "${attach_archive}.sha256" ]] && command -v sha256sum >/dev/null 2>&1; then
  expected="$(awk '{print $1}' "${attach_archive}.sha256")"
  actual="$(sha256sum "$attach_archive" | awk '{print $1}')"
  [[ "$expected" == "$actual" ]] || die "checksum mismatch for $attach_archive"
  note "Attachments checksum verified."
fi

restore_attachments() {
  local archive="$1" dir="$2"
  if [[ ! -f "$archive" ]]; then
    note "No attachments archive at ${archive}; database restored without files."
    return 0
  fi
  local parent tmp old
  parent="$(dirname "$dir")"
  mkdir -p "$parent"
  tmp="$(mktemp -d "${parent}/.attachments-restore.XXXXXX")"
  if ! tar -xzf "$archive" -C "$tmp" --strip-components=1; then
    rm -rf "$tmp"
    die "failed to extract attachments archive: $archive"
  fi
  old="${parent}/.attachments-old.$$"
  rm -rf "$old"
  if [[ -d "$dir" ]]; then mv "$dir" "$old"; fi
  mv "$tmp" "$dir"
  rm -rf "$old"
  note "Restored attachments into ${dir}."
}

if [[ "$mode" == "auto" ]]; then
  if db_running; then
    mode="docker"
  else
    mode="host"
  fi
fi

if [[ "$mode" == "docker" ]]; then
  require_docker
  db_running || die "the db container is not running; start it with 'docker compose up -d db'"
else
  command -v pg_restore >/dev/null 2>&1 || die "pg_restore is not installed on the host"
fi

if [[ "$assume_yes" -ne 1 ]]; then
  note "This replaces the current database contents in ${mode} mode."
  printf 'Type "restore" to continue: '
  read -r answer
  [[ "$answer" == "restore" ]] || die "cancelled"
fi

if [[ "$mode" == "docker" ]]; then
  if app_running; then
    note "Stopping the app to avoid writes during restore…"
    docker compose stop app >/dev/null
  fi
  note "Restoring ${dump}…"
  docker compose exec -T db pg_restore \
    -U "$pg_user" -d "$pg_database" \
    --clean --if-exists --no-owner --no-privileges --single-transaction \
    < "$dump"
  restore_attachments "$attach_archive" "$attach_dir"
  note "Starting the app…"
  docker compose up -d app >/dev/null
  if wait_for_health; then
    note "Restore complete; app is healthy at ${APP_URL}."
  else
    note "Restore finished but the app did not become healthy. Check 'docker compose logs app'."
    exit 1
  fi
else
  url="${DATABASE_URL:-postgresql://work:work@localhost:5433/work_data}"
  note "Restoring ${dump}…"
  pg_restore "$url" \
    --clean --if-exists --no-owner --no-privileges --single-transaction "$dump"
  restore_attachments "$attach_archive" "$attach_dir"
  note "Restore complete. Restart the app if it is running."
fi
