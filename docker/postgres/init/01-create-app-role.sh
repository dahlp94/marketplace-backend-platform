#!/bin/bash
# Provision the application login without rotating existing credentials.
# Runs on fresh clusters; see README for existing-volume provisioning.
# Passwords are not process arguments. Base64 in the temporary file is a transfer encoding, not protection.

set -euo pipefail

umask 077

VALIDATOR="/usr/local/bin/validate-app-role.sh"
secret_file=""
statement_file=""
error_file=""
cleanup() {
  if [[ -n "${secret_file}" ]]; then
    rm -f "${secret_file}"
  fi
  if [[ -n "${statement_file}" ]]; then
    rm -f "${statement_file}"
  fi
  if [[ -n "${error_file}" ]]; then
    rm -f "${error_file}"
  fi
}
trap cleanup EXIT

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
require_nonblank POSTGRES_PASSWORD
require_nonblank APP_DB_PASSWORD

if [[ "${POSTGRES_USER}" == "marketplace_app" ]]; then
  printf '%s\n' \
    "POSTGRES_USER must not be marketplace_app. The bootstrap administrator and the application login must be distinct." \
    >&2
  exit 1
fi

if [[ ! -x "${VALIDATOR}" ]]; then
  printf '%s\n' "The read-only role validator is not executable at ${VALIDATOR}." >&2
  exit 1
fi

psql_admin() {
  psql \
    -X \
    -q \
    -w \
    -v ON_ERROR_STOP=1 \
    --username "${POSTGRES_USER}" \
    --dbname "${POSTGRES_DB}" \
    "$@"
}

role_status="$("${VALIDATOR}")"
role_status="${role_status//[[:space:]]/}"

create_role() {
  if ! command -v base64 >/dev/null 2>&1; then
    printf '%s\n' "base64 is required to provision marketplace_app without putting the password on a command line." >&2
    exit 1
  fi
  secret_file="$(mktemp)"
  statement_file="$(mktemp)"
  error_file="$(mktemp)"
  # Base64 keeps arbitrary characters intact for the text copy. It does not protect the password.
  base64_help="$(base64 --help 2>&1 || true)"
  if [[ "${base64_help}" == *"-w"* ]]; then
    printf '%s' "${APP_DB_PASSWORD}" | base64 -w 0 >"${secret_file}"
  else
    printf '%s' "${APP_DB_PASSWORD}" | base64 | tr -d '\n' >"${secret_file}"
  fi
  printf '\n' >>"${secret_file}"
  cat >"${statement_file}" <<'SQL'
\set VERBOSITY terse
CREATE TEMP TABLE app_password_transfer (
  encoded text
);
SQL
  printf "\\copy app_password_transfer (encoded) FROM '%s'\n" "${secret_file}" >>"${statement_file}"
  cat >>"${statement_file}" <<'SQL'
DO $$
DECLARE
  app_password text;
BEGIN
  SELECT convert_from(decode(encoded, 'base64'), 'UTF8')
    INTO app_password
  FROM app_password_transfer;
  IF app_password IS NULL OR btrim(app_password) = '' THEN
    RAISE EXCEPTION 'application password is unset or empty';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'marketplace_app') THEN
    RAISE EXCEPTION 'application role already exists';
  END IF;
  EXECUTE format(
    'CREATE ROLE marketplace_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
    app_password
  );
END
$$;
DROP TABLE app_password_transfer;
SQL
  set +e
  psql_admin -f "${statement_file}" >/dev/null 2>"${error_file}"
  status=$?
  set -e
  if [[ "${status}" -ne 0 ]]; then
    # Server diagnostics can quote the statement, so only known credential-free lines are repeated.
    while IFS= read -r line || [[ -n "${line}" ]]; do
      case "${line}" in
        "ERROR:  application password is unset or empty"|"ERROR:  application role already exists")
          printf '%s\n' "${line}" >&2
          ;;
      esac
    done <"${error_file}"
    printf '%s\n' "Could not create marketplace_app. The role was not changed, and server output was discarded." >&2
    exit 1
  fi
  rm -f "${secret_file}" "${statement_file}" "${error_file}"
  secret_file=""
  statement_file=""
  error_file=""
}

grant_connect() {
  psql_admin <<'SQL'
\getenv db_name POSTGRES_DB
GRANT CONNECT ON DATABASE :"db_name" TO marketplace_app;
SQL
}

verify_app_login() {
  local host_ip candidate status
  host_ip=""
  for candidate in $(hostname -i 2>/dev/null); do
    if [[ "${candidate}" != "127.0.0.1" && "${candidate}" != "::1" ]]; then
      host_ip="${candidate}"
      break
    fi
  done
  if [[ -z "${host_ip}" ]]; then
    printf '%s\n' \
      "Could not find a non-loopback address for marketplace_app password authentication." \
      >&2
    return 1
  fi
  set +e
  # The password stays in the child environment. Client stderr is discarded so it cannot be repeated.
  PGPASSWORD="${APP_DB_PASSWORD}" psql \
    -X \
    -q \
    -w \
    -v ON_ERROR_STOP=1 \
    --host "${host_ip}" \
    --port 5432 \
    --username marketplace_app \
    --dbname "${POSTGRES_DB}" \
    --command "SELECT 1" \
    >/dev/null 2>/dev/null
  status=$?
  set -e
  if [[ "${status}" -ne 0 ]]; then
    printf '%s\n' "Password authentication for marketplace_app failed." >&2
    return 1
  fi
}

case "${role_status}" in
  missing)
    create_role
    grant_connect
    ;;
  compatible)
    if ! verify_app_login; then
      printf '%s\n' \
        "The role marketplace_app already exists with the required attributes, but authentication with APP_DB_PASSWORD failed." \
        "The stored password was not changed." \
        "Align APP_DB_PASSWORD with the existing password, or reset the role password explicitly in a psql session." \
        "Existing data is left in place." \
        >&2
      exit 1
    fi
    grant_connect
    ;;
  conflict)
    printf '%s\n' \
      "The role marketplace_app already exists and its attributes, ownership, or memberships do not match the application login." \
      "The script did not change the role, its password, its memberships, or database ownership." \
      "Inspect the role and reconcile it explicitly. Existing data is left in place." \
      >&2
    exit 1
    ;;
  *)
    printf '%s\n' "Could not determine the state of role marketplace_app." >&2
    exit 1
    ;;
esac
