#!/usr/bin/env bash
# Give the `app_login` role a password. Idempotent; safe to re-run after `supabase db reset`.
#
# The password lives in .env (gitignored) and is applied by an operator, never by a
# migration — a migration is committed, and a committed password is a leaked one.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  # shellcheck disable=SC1091
  set -a && source .env && set +a
fi

: "${APP_DB_PASSWORD:?set APP_DB_PASSWORD in .env}"
ADMIN_URL="${SUPABASE_DB_ADMIN_URL:-postgresql://postgres:postgres@127.0.0.1:54322/postgres}"

# Via stdin, not -c: psql does not interpolate :'variables' in a -c command string.
psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASSWORD" <<'SQL'
ALTER ROLE app_login LOGIN PASSWORD :'pw';
SQL

echo "app_login password set."
