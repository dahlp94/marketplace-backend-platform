#!/bin/bash
# Copy the Compose file secret before PostgreSQL drops to the postgres user.
# Compose v2.24.5 mounts file secrets as root mode 0600 and ignores uid, gid, and mode.
# Init scripts run after gosu, so the readable copy has to exist first.
# Later `docker compose exec` uses the same path from the container environment.

set -euo pipefail
# The official entrypoint creates /var/lib/postgresql/18 with the current
# umask and only chowns PGDATA. A 077 umask leaves that parent unreachable
# by the postgres user after gosu. The secret copy sets its own mode.
previous_umask="$(umask)"
umask 077

secret_src="/run/secrets/marketplace_migration_db_password"
secret_dst="/run/marketplace/migration_db_password"

if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD+x}" == "x" ]]; then
  printf '%s\n' \
    "set only one of MARKETPLACE_MIGRATION_DB_PASSWORD and MARKETPLACE_MIGRATION_DB_PASSWORD_FILE" \
    >&2
  exit 1
fi
if [[ ! -f "${secret_src}" || ! -r "${secret_src}" ]]; then
  printf '%s\n' "migration password file is not readable: ${secret_src}" >&2
  exit 1
fi

install -d -m 0700 -o postgres -g postgres /run/marketplace
install -m 0400 -o postgres -g postgres "${secret_src}" "${secret_dst}"
export MARKETPLACE_MIGRATION_DB_PASSWORD_FILE="${secret_dst}"
umask "${previous_umask}"

exec /usr/local/bin/docker-entrypoint.sh "$@"
