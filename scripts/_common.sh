#!/usr/bin/env bash
# Shared helpers for the install/upgrade/backup/restore scripts.
# This file is sourced, not executed, so it has no side effects.

APP_URL="${APP_URL:-http://localhost:8010}"

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

note() {
  printf '%s\n' "$*"
}

require_docker() {
  command -v docker >/dev/null 2>&1 || die "docker is required"
  docker compose version >/dev/null 2>&1 || die "docker compose v2 is required"
}

db_running() {
  docker compose ps --status running --quiet db 2>/dev/null | grep -q .
}

app_running() {
  docker compose ps --status running --quiet app 2>/dev/null | grep -q .
}

# Poll the HTTP health endpoint. Returns non-zero when it never becomes ready.
wait_for_health() {
  local tries="${1:-30}"
  local attempt=0
  while (( attempt < tries )); do
    if curl -fsS --max-time 3 "$APP_URL/api/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
    attempt=$((attempt + 1))
  done
  return 1
}
