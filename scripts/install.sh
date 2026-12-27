#!/usr/bin/env bash
# Install and start Work Data with Docker Compose.
#
# Usage: ./scripts/install.sh
set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_common.sh
source scripts/_common.sh

usage() {
  cat <<'EOF'
Install and start the app (builds the image, starts PostgreSQL, applies
migrations and seeds generated demo data if the database is empty).

  -h, --help   show this help

Requires Docker + Compose v2. Data persists in the pgdata volume.
Ports: app http://localhost:8010, PostgreSQL localhost:5433.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
done

require_docker

note "Building and starting (the first run can take a few minutes)…"
docker compose up -d --build --wait --wait-timeout 300

if ! wait_for_health 30; then
  note "The app did not become healthy. Recent logs:"
  docker compose logs --tail 40 app >&2 || true
  exit 1
fi

note "Seeding generated demo data if the database is empty…"
docker compose exec -T app python scripts/seed_demo.py

note ""
note "Work Data API is running at ${APP_URL}"
note "API health: ${APP_URL}/api/health"
note "Regenerate demo data: docker compose exec -T app python scripts/seed_demo.py --reset"
