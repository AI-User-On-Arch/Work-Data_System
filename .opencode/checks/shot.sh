#!/usr/bin/env bash
# Headless screenshot + DOM smoke check for one Work Data route (signed in).
# usage: shot.sh <hash-route> <out.png> <expected-text>
#          [--no-login] [--dark] [--phone]
#          [--absent <text>] [--absent-selector <css>]
#
# Signs in through POST /api/auth/login with an ephemeral check user created
# via scripts/create_user.py (random password per run, never stored in the
# repo). --no-login skips the user/login step (cookie-less browser context).
# --dark clicks the sidebar theme toggle and verifies Look B dark tokens.
# If the running app predates auth (login endpoint 404), continues without a
# session so the same checks work on legacy builds.
set -uo pipefail
route="${1:-}"
out="${2:-}"
expect="${3:-}"
if [ -z "$route" ] || [ -z "$out" ] || [ -z "$expect" ]; then
  echo "usage: shot.sh <hash-route> <out.png> <expected-text> [--no-login] [--dark] [--phone] [--absent <text>] [--absent-selector <css>]" >&2
  exit 64
fi
shift 3

no_login=0
dark=0
phone=0
absent=""
absent_sel=""
while [ $# -gt 0 ]; do
  case "$1" in
    --no-login) no_login=1 ;;
    --dark) dark=1 ;;
    --phone) phone=1 ;;
    --absent)
      [ $# -ge 2 ] || { echo "error: --absent needs a value" >&2; exit 64; }
      absent="$2"; shift ;;
    --absent-selector)
      [ $# -ge 2 ] || { echo "error: --absent-selector needs a value" >&2; exit 64; }
      absent_sel="$2"; shift ;;
    *)
      echo "error: unknown option: $1" >&2; exit 64 ;;
  esac
  shift
done

cd "$(dirname "$0")/../.." || exit 1
mkdir -p .opencode/artifacts
out_abs="$PWD/$out"

mkdir -p /tmp/opencode

# Serialize the shared check user's password set + sign-in across concurrent
# checks. The lock is held until this script and its node child exit; login
# happens inside shot.cjs while the lock is still held.
if [ "$no_login" -eq 0 ]; then
  command -v flock >/dev/null 2>&1 || { echo "error: flock is required" >&2; exit 7; }
  exec 9>"/tmp/opencode/wd-check-user.lock"
  flock 9
fi
tmp=$(mktemp -d /tmp/opencode/wd-shot-XXXXXX)
chmod 700 "$tmp"
trap 'rm -rf "$tmp"' EXIT

base="${APP_URL:-http://localhost:8010}"
base="${base%/}"

code=$(curl -s -o /dev/null -w '%{http_code}' "$base/" || echo 000)
if [ "$code" != "200" ]; then
  echo "error: GET / returned $code" >&2
  exit 2
fi
health=$(curl -s "$base/api/health" || true)
case "$health" in
  *'"status":"ok"'*) ;;
  *) echo "error: API health not ok: $health" >&2; exit 2 ;;
esac

# -- ephemeral check user (never written to the repo; password only in env) --
check_email="${WD_CHECK_EMAIL:-check-member@example.com}"
check_name="Check Member"
check_role="member"

if [ "$no_login" -eq 0 ]; then
  py="${PY:-.venv/bin/python}"
  [ -x "$py" ] || py="python3"

  # Random per-run password, 48 hex chars (valid 8-72 UTF-8 bytes).
  WD_PASSWORD="$(openssl rand -hex 24)"
  export WD_PASSWORD

  setup_out=$(PYTHONPATH=. "$py" scripts/create_user.py \
    --email "$check_email" --name "$check_name" --role "$check_role" 2>&1)
  rc=$?
  if [ "$rc" -ne 0 ]; then
    case "$setup_out" in
      *"already exists"*)
        # Idempotent re-run: reset the check user's password (script prints the
        # new random one once; keep it in memory only) and revoke old sessions.
        reset_out=$(PYTHONPATH=. "$py" scripts/create_user.py \
          --email "$check_email" --reset-password 2>&1)
        rc=$?
        if [ "$rc" -eq 0 ]; then
          WD_PASSWORD=$(printf '%s\n' "$reset_out" \
            | sed -n 's/^Generated password (shown once): //p' | tail -n 1)
        else
          echo "error: check user reset failed: $(printf '%s' "$reset_out" | tail -n 1)" >&2
          exit 7
        fi
        ;;
      *)
        echo "error: check user setup failed: $(printf '%s' "$setup_out" | tail -n 1)" >&2
        exit 7
        ;;
    esac
  fi
  if [ -z "${WD_PASSWORD:-}" ]; then
    echo "error: check user password unavailable" >&2
    exit 7
  fi
  export WD_PASSWORD
fi

# The app handles session cookies; Playwright's browser context shares cookies
# between context.request and pages.
export WD_BASE="$base"
export WD_ROUTE="$route"
export WD_OUT="$out_abs"
export WD_EXPECT="$expect"
export WD_EMAIL="$check_email"
export WD_NO_LOGIN="$no_login"
export WD_DARK="$dark"
export WD_PHONE="$phone"
export WD_ABSENT="$absent"
export WD_ABSENT_SELECTOR="$absent_sel"
export NODE_PATH="${NODE_PATH:-/usr/lib/node_modules}"

node .opencode/checks/shot.cjs
rc=$?
exit "$rc"
