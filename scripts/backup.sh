#!/usr/bin/env bash
# Back up the PostgreSQL database and uploaded attachments into data/backups/.
#
# Works in both modes:
#   - Docker: runs pg_dump inside the running db container (default when up)
#   - Host:   uses pg_dump with DATABASE_URL
#
# Attachments live on disk at ATTACHMENTS_DIR (default data/attachments, bind
# mounted in Docker) and are archived next to the dump as
# attachments-<stamp>.tar.gz.
#
# Usage: ./scripts/backup.sh [--docker|--host] [--keep N] [--out DIR]
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_common.sh
source scripts/_common.sh

mode="auto"
keep="14"
backup_dir="${BACKUP_DIR:-data/backups}"
attach_dir="${ATTACHMENTS_DIR:-data/attachments}"
pg_user="${PGUSER:-work}"
pg_database="${PGDATABASE:-work_data}"

usage() {
  cat <<'EOF'
Back up the database and attachments.

  --docker     run pg_dump inside the db container
  --host       use pg_dump from the host with DATABASE_URL
  --keep N     keep the N newest dumps (default 14; 0 keeps all)
  --out DIR    backup directory (default data/backups)
  -h, --help   show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --docker) mode="docker"; shift ;;
    --host) mode="host"; shift ;;
    --keep) keep="${2:?--keep needs a number}"; shift 2 ;;
    --out) backup_dir="${2:?--out needs a directory}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
done

[[ "$keep" =~ ^[0-9]+$ ]] || die "--keep must be a non-negative integer"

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
  command -v pg_dump >/dev/null 2>&1 || die "pg_dump is not installed on the host"
fi

mkdir -p "$backup_dir"
stamp="$(date +%Y%m%d-%H%M%S)"
target="${backup_dir}/work-data-${stamp}.dump"

note "Backing up (${mode}) to ${target}…"
if [[ "$mode" == "docker" ]]; then
  docker compose exec -T db pg_dump -U "$pg_user" -d "$pg_database" -Fc > "$target"
else
  url="${DATABASE_URL:-postgresql://work:work@localhost:5433/work_data}"
  pg_dump "$url" -Fc -f "$target"
fi

[[ -s "$target" ]] || die "backup file is empty: ${target}"

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$target" > "${target}.sha256"
fi

attach_archive="${backup_dir}/attachments-${stamp}.tar.gz"
if [[ -d "$attach_dir" ]]; then
  note "Archiving attachments from ${attach_dir}…"
  tar -czf "$attach_archive" -C "$(dirname "$attach_dir")" "$(basename "$attach_dir")"
  [[ -s "$attach_archive" ]] || die "attachments archive is empty: ${attach_archive}"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$attach_archive" > "${attach_archive}.sha256"
  fi
else
  note "No attachments directory at ${attach_dir}; skipping attachments archive."
fi

if [[ "$keep" -gt 0 ]]; then
  # shellcheck disable=SC2012
  ls -1t "${backup_dir}"/work-data-*.dump 2>/dev/null \
    | tail -n +$((keep + 1)) \
    | while read -r old; do
        old_stamp="${old##*work-data-}"
        old_stamp="${old_stamp%.dump}"
        rm -f "$old" "${old}.sha256"
        rm -f "${backup_dir}/attachments-${old_stamp}.tar.gz" \
          "${backup_dir}/attachments-${old_stamp}.tar.gz.sha256"
        note "Pruned old backup ${old}"
      done
fi

note "Backed up to ${target}"
