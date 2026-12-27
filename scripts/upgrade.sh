#!/usr/bin/env bash
# Upgrade an existing installation: backup, rebuild, migrate, restart.
#
# Usage: ./scripts/upgrade.sh [--no-backup] [--no-pull]
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_common.sh
source scripts/_common.sh

do_backup=1
do_pull=1

usage() {
  cat <<'EOF'
Upgrade the Docker installation.

  1. back up the database (unless --no-backup)
  2. build the new image (with --pull unless --no-pull)
  3. apply pending migrations
  4. recreate the app and wait for health

  --no-backup   skip the pre-upgrade backup
  --no-pull     do not pull newer base images
  -h, --help    show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-backup) do_backup=0; shift ;;
    --no-pull) do_pull=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
done

require_docker

if ! db_running; then
  note "Starting the database…"
  docker compose up -d db --wait --wait-timeout 120
fi

if [[ "$do_backup" -eq 1 ]]; then
  note "Backing up before the upgrade…"
  ./scripts/backup.sh --docker
else
  note "Skipping the pre-upgrade backup (--no-backup)."
fi

build_args=(app)
if [[ "$do_pull" -eq 1 ]]; then
  build_args=(--pull app)
fi
note "Building the new image…"
docker compose build "${build_args[@]}"

note "Applying database migrations…"
docker compose run --rm --no-deps app python scripts/migrate.py

note "Recreating the app…"
docker compose up -d --wait --wait-timeout 300 app

if wait_for_health 30; then
  note ""
  note "Upgrade complete:"
  curl -fsS --max-time 5 "${APP_URL}/api/health"
  note ""
else
  note "The app did not become healthy. Recent logs:"
  docker compose logs --tail 40 app >&2 || true
  exit 1
fi
