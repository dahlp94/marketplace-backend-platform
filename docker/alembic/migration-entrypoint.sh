#!/bin/bash
# Copy the Compose file secret to a mode 0400 file owned by uid 10001, then
# run the one-off command as that user. Compose v2.24.5 mounts the secret as
# root mode 0600 and ignores uid, gid, and mode. This file is not the API server.

set -euo pipefail
umask 077

if [[ "$#" -lt 1 ]]; then
  printf '%s\n' "A migration command is required." >&2
  exit 1
fi
if [[ "$1" == "uvicorn" ]]; then
  printf '%s\n' \
    "compose.alembic.yaml starts one-off Alembic commands. It does not start the API server." \
    >&2
  exit 1
fi
if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD+x}" == "x" ]]; then
  printf '%s\n' \
    "set only one of MARKETPLACE_MIGRATION_DB_PASSWORD and MARKETPLACE_MIGRATION_DB_PASSWORD_FILE" \
    >&2
  exit 1
fi

secret_src="/run/secrets/marketplace_migration_db_password"
secret_dst="/run/marketplace/migration_db_password"
if [[ ! -f "${secret_src}" || ! -r "${secret_src}" ]]; then
  printf '%s\n' "migration password file is not readable: ${secret_src}" >&2
  exit 1
fi

install -d -m 0700 -o 10001 -g 10001 /run/marketplace
install -m 0400 -o 10001 -g 10001 "${secret_src}" "${secret_dst}"
export MARKETPLACE_MIGRATION_DB_PASSWORD_FILE="${secret_dst}"

exec python -c 'import os, sys; os.setgid(10001); os.setuid(10001); os.execvp(sys.argv[1], sys.argv[1:])' "$@"
