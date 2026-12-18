#!/bin/bash
# Read-only compatibility check for the marketplace_migrator login.
# Prints missing, compatible, or conflict. --require succeeds only when compatible.
# Not used by the database healthcheck or FastAPI startup.

set -euo pipefail

mode="report"
if [[ $# -eq 1 && "${1}" == "--require" ]]; then
  mode="require"
elif [[ $# -ne 0 ]]; then
  printf '%s\n' "Usage: validate-migration-role.sh [--require]" >&2
  exit 2
fi

require_nonblank() {
  local name="$1"
  local value="${!name-}"
  if [[ -z "${value}" || -z "${value//[[:space:]]/}" ]]; then
    printf '%s is unset or empty.\n' "${name}" >&2
    exit 1
  fi
}

require_nonblank POSTGRES_USER
require_nonblank POSTGRES_DB

role_status="$(
  psql \
    -X \
    -q \
    -w \
    -t \
    -A \
    -v ON_ERROR_STOP=1 \
    --username "${POSTGRES_USER}" \
    --dbname "${POSTGRES_DB}" \
    <<'SQL'
SELECT CASE
  WHEN NOT EXISTS (
    SELECT 1 FROM pg_roles WHERE rolname = 'marketplace_migrator'
  ) THEN 'missing'
  WHEN EXISTS (
    SELECT 1
    FROM pg_roles role
    WHERE role.rolname = 'marketplace_migrator'
      AND role.rolcanlogin
      AND NOT role.rolsuper
      AND NOT role.rolcreatedb
      AND NOT role.rolcreaterole
      AND NOT role.rolreplication
      AND NOT role.rolbypassrls
      AND NOT EXISTS (
        SELECT 1
        FROM pg_database
        WHERE datname = current_database()
          AND datdba = role.oid
      )
      AND NOT EXISTS (
        SELECT 1
        FROM pg_auth_members membership
        WHERE membership.member = role.oid
      )
  ) THEN 'compatible'
  ELSE 'conflict'
END;
SQL
)"
role_status="${role_status//[[:space:]]/}"

case "${role_status}" in
  missing|compatible|conflict)
    ;;
  *)
    printf '%s\n' "Could not determine the state of role marketplace_migrator." >&2
    exit 1
    ;;
esac

printf '%s\n' "${role_status}"
if [[ "${mode}" == "require" && "${role_status}" != "compatible" ]]; then
  printf '%s\n' \
    "Role marketplace_migrator is ${role_status}. The role was not modified." \
    >&2
  exit 1
fi
