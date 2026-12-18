#!/bin/bash
# Read-only privilege and ownership check for the marketplace schema.
# Prints one status token. --require succeeds only when the token is ok.
# --preflight ignores gaps the provisioning script is about to fill
# (missing roles, missing schema, missing CONNECT, missing USAGE) and
# fails on incompatible privileges that already exist.
# Does not revoke privileges or change ownership. Not a healthcheck.
#
# Global default ACLs are stored with defaclnamespace = 0. Schema-specific
# rows use the schema oid. PostgreSQL adds schema-specific grants on top of
# global grants; a schema grant does not cancel a global grant.
# A null database ACL is the built-in default. PUBLIC CONNECT and TEMPORARY
# belong to that default and are not rejected. database-create also matches
# a PUBLIC entry in the effective ACL when neither login exists.

set -euo pipefail

umask 077

mode="report"
if [[ $# -eq 1 && "${1}" == "--require" ]]; then
  mode="require"
elif [[ $# -eq 1 && "${1}" == "--preflight" ]]; then
  mode="preflight"
elif [[ $# -ne 0 ]]; then
  printf '%s\n' "Usage: validate-migration-boundary.sh [--require|--preflight]" >&2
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

error_file="$(mktemp)"
cleanup() {
  rm -f "${error_file}"
}
trap cleanup EXIT

set +e
status="$(
  psql \
    -X \
    -q \
    -w \
    -t \
    -A \
    -v ON_ERROR_STOP=1 \
    -v mode="${mode}" \
    --username "${POSTGRES_USER}" \
    --dbname "${POSTGRES_DB}" \
    <<'SQL'
WITH present AS (
  SELECT
    EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'marketplace_migrator') AS has_migrator,
    EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'marketplace_app') AS has_app,
    EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'marketplace') AS has_schema
),
unsafe_default AS (
  SELECT
    default_acl.defaclobjtype AS objtype
  FROM pg_roles migrator
  JOIN pg_default_acl default_acl ON default_acl.defaclrole = migrator.oid
  CROSS JOIN LATERAL aclexplode(default_acl.defaclacl) AS acl
  WHERE migrator.rolname = 'marketplace_migrator'
    AND default_acl.defaclobjtype IN ('r', 'S')
    AND (
      default_acl.defaclnamespace = 0
      OR default_acl.defaclnamespace = (
        SELECT namespace.oid
        FROM pg_namespace namespace
        WHERE namespace.nspname = 'marketplace'
      )
    )
    AND CASE
      WHEN acl.grantee = 0 THEN true
      WHEN acl.grantee = (
        SELECT app.oid FROM pg_roles app WHERE app.rolname = 'marketplace_app'
      ) THEN true
      WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'marketplace_app')
        THEN pg_catalog.pg_has_role('marketplace_app'::name, acl.grantee, 'USAGE')
      ELSE false
    END
),
candidates AS (
  SELECT 10 AS ord, 'migrator-missing'::text AS status, false AS blocking
  FROM present
  WHERE NOT has_migrator
  UNION ALL
  SELECT 20, 'app-missing', false
  FROM present
  WHERE NOT has_app
  UNION ALL
  SELECT 30, 'membership', true
  FROM present
  WHERE EXISTS (
    SELECT 1
    FROM pg_auth_members membership
    JOIN pg_roles member ON member.oid = membership.member
    WHERE member.rolname IN ('marketplace_app', 'marketplace_migrator')
  )
  UNION ALL
  SELECT 40, 'database-create', true
  FROM present
  WHERE (
    CASE
      WHEN NOT has_migrator THEN false
      ELSE has_database_privilege('marketplace_migrator', current_database(), 'CREATE')
    END
    OR CASE
      WHEN NOT has_app THEN false
      ELSE has_database_privilege('marketplace_app', current_database(), 'CREATE')
    END
    OR EXISTS (
      SELECT 1
      FROM pg_catalog.pg_database AS current_db
      CROSS JOIN LATERAL pg_catalog.aclexplode(
        COALESCE(
          current_db.datacl,
          pg_catalog.acldefault('d'::"char", current_db.datdba)
        )
      ) AS acl
      WHERE current_db.datname = current_database()
        AND acl.grantee = 0
        AND acl.privilege_type = 'CREATE'
    )
  )
  UNION ALL
  SELECT 50, 'migrator-connect', false
  FROM present
  WHERE CASE
    WHEN NOT has_migrator THEN false
    ELSE NOT has_database_privilege('marketplace_migrator', current_database(), 'CONNECT')
  END
  UNION ALL
  SELECT 60, 'app-connect', false
  FROM present
  WHERE CASE
    WHEN NOT has_app THEN false
    ELSE NOT has_database_privilege('marketplace_app', current_database(), 'CONNECT')
  END
  UNION ALL
  SELECT 70, 'schema-missing', false
  FROM present
  WHERE NOT has_schema
  UNION ALL
  SELECT 80, 'schema-owner', true
  FROM present
  WHERE has_schema
    AND (
      SELECT owner_role.rolname
      FROM pg_namespace namespace
      JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
      WHERE namespace.nspname = 'marketplace'
    ) IS DISTINCT FROM 'marketplace_migrator'
  UNION ALL
  SELECT 90, 'app-schema-usage', false
  FROM present
  WHERE CASE
    WHEN NOT has_schema OR NOT has_app THEN false
    ELSE NOT has_schema_privilege('marketplace_app', 'marketplace', 'USAGE')
  END
  UNION ALL
  SELECT 100, 'app-schema-create', true
  FROM present
  WHERE (
    CASE
      WHEN NOT has_schema OR NOT has_app THEN false
      ELSE has_schema_privilege('marketplace_app', 'marketplace', 'CREATE')
    END
    OR EXISTS (
      SELECT 1
      FROM pg_namespace namespace
      CROSS JOIN LATERAL aclexplode(namespace.nspacl) AS acl
      WHERE namespace.nspname = 'marketplace'
        AND acl.grantee = 0
        AND acl.privilege_type = 'CREATE'
    )
  )
  UNION ALL
  SELECT 110, 'migrator-schema-create', true
  FROM present
  WHERE CASE
    WHEN NOT has_schema OR NOT has_migrator THEN false
    ELSE NOT has_schema_privilege('marketplace_migrator', 'marketplace', 'CREATE')
  END
  UNION ALL
  SELECT 120, 'public-create', true
  FROM present
  WHERE (
    CASE
      WHEN NOT has_app THEN false
      ELSE has_schema_privilege('marketplace_app', 'public', 'CREATE')
    END
    OR CASE
      WHEN NOT has_migrator THEN false
      ELSE has_schema_privilege('marketplace_migrator', 'public', 'CREATE')
    END
    OR EXISTS (
      SELECT 1
      FROM pg_namespace namespace
      CROSS JOIN LATERAL aclexplode(namespace.nspacl) AS acl
      WHERE namespace.nspname = 'public'
        AND acl.grantee = 0
        AND acl.privilege_type = 'CREATE'
    )
  )
  UNION ALL
  SELECT 130, 'default-table-privilege', true
  FROM present
  WHERE has_migrator
    AND EXISTS (SELECT 1 FROM unsafe_default WHERE objtype = 'r')
  UNION ALL
  SELECT 140, 'default-sequence-privilege', true
  FROM present
  WHERE has_migrator
    AND EXISTS (SELECT 1 FROM unsafe_default WHERE objtype = 'S')
  UNION ALL
  SELECT 150, 'version-owner', true
  FROM present
  WHERE COALESCE((
    SELECT owner_role.rolname IS DISTINCT FROM 'marketplace_migrator'
    FROM pg_class relation
    JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
    JOIN pg_roles owner_role ON owner_role.oid = relation.relowner
    WHERE namespace.nspname = 'marketplace'
      AND relation.relname = 'alembic_version'
  ), false)
  UNION ALL
  SELECT 160, 'version-privilege', true
  FROM present
  WHERE (
    CASE
      WHEN NOT has_app THEN false
      ELSE COALESCE((
      SELECT
        has_table_privilege('marketplace_app', relation.oid, 'SELECT')
        OR has_table_privilege('marketplace_app', relation.oid, 'INSERT')
        OR has_table_privilege('marketplace_app', relation.oid, 'UPDATE')
        OR has_table_privilege('marketplace_app', relation.oid, 'DELETE')
        OR has_table_privilege('marketplace_app', relation.oid, 'TRUNCATE')
        OR has_table_privilege('marketplace_app', relation.oid, 'REFERENCES')
        OR has_table_privilege('marketplace_app', relation.oid, 'TRIGGER')
        OR has_table_privilege('marketplace_app', relation.oid, 'MAINTAIN')
        OR EXISTS (
          SELECT 1
          FROM pg_attribute attribute
          WHERE attribute.attrelid = relation.oid
            AND attribute.attnum > 0
            AND NOT attribute.attisdropped
            AND (
              has_column_privilege('marketplace_app', relation.oid, attribute.attnum, 'SELECT')
              OR has_column_privilege('marketplace_app', relation.oid, attribute.attnum, 'INSERT')
              OR has_column_privilege('marketplace_app', relation.oid, attribute.attnum, 'UPDATE')
              OR has_column_privilege('marketplace_app', relation.oid, attribute.attnum, 'REFERENCES')
            )
        )
      FROM pg_class relation
      JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
      WHERE namespace.nspname = 'marketplace'
        AND relation.relname = 'alembic_version'
    ), false)
    END
    OR EXISTS (
      SELECT 1
      FROM pg_class relation
      JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
      CROSS JOIN LATERAL aclexplode(relation.relacl) AS acl
      WHERE namespace.nspname = 'marketplace'
        AND relation.relname = 'alembic_version'
        AND acl.grantee = 0
        AND acl.privilege_type IN (
          'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
          'REFERENCES', 'TRIGGER', 'MAINTAIN'
        )
    )
    OR EXISTS (
      SELECT 1
      FROM pg_class relation
      JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
      JOIN pg_attribute attribute ON attribute.attrelid = relation.oid
      CROSS JOIN LATERAL aclexplode(attribute.attacl) AS acl
      WHERE namespace.nspname = 'marketplace'
        AND relation.relname = 'alembic_version'
        AND attribute.attnum > 0
        AND NOT attribute.attisdropped
        AND acl.grantee = 0
        AND acl.privilege_type IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES')
    )
  )
  UNION ALL
  SELECT 170, 'object-owner', true
  FROM present
  WHERE has_schema
    AND EXISTS (
      SELECT 1
      FROM pg_class relation
      JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
      JOIN pg_roles owner_role ON owner_role.oid = relation.relowner
      WHERE namespace.nspname = 'marketplace'
        AND relation.relkind IN ('r', 'p', 'S', 'v', 'm', 'i')
        AND owner_role.rolname <> 'marketplace_migrator'
    )
  UNION ALL
  SELECT 180, 'sequence-privilege', true
  FROM present
  WHERE (
    CASE
      WHEN NOT has_app OR NOT has_schema THEN false
      ELSE EXISTS (
        SELECT 1
        FROM pg_class relation
        JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = 'marketplace'
          AND relation.relkind = 'S'
          AND (
            has_sequence_privilege('marketplace_app', relation.oid, 'USAGE')
            OR has_sequence_privilege('marketplace_app', relation.oid, 'SELECT')
            OR has_sequence_privilege('marketplace_app', relation.oid, 'UPDATE')
          )
      )
    END
    OR EXISTS (
      SELECT 1
      FROM pg_class relation
      JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
      CROSS JOIN LATERAL aclexplode(relation.relacl) AS acl
      WHERE namespace.nspname = 'marketplace'
        AND relation.relkind = 'S'
        AND acl.grantee = 0
        AND acl.privilege_type IN ('USAGE', 'SELECT', 'UPDATE')
    )
  )
)
SELECT COALESCE(
  (
    SELECT status
    FROM candidates
    WHERE :'mode' <> 'preflight' OR blocking
    ORDER BY ord
    LIMIT 1
  ),
  'ok'
);
SQL
)" 2>"${error_file}"
query_status=$?
set -e
if [[ "${query_status}" -ne 0 ]]; then
  printf '%s\n' "Could not validate migration privileges." >&2
  exit 1
fi
status="${status//[[:space:]]/}"

case "${status}" in
  ok|migrator-missing|app-missing|membership|database-create|migrator-connect|app-connect|schema-missing|schema-owner|app-schema-usage|app-schema-create|migrator-schema-create|public-create|default-table-privilege|default-sequence-privilege|version-owner|version-privilege|object-owner|sequence-privilege)
    ;;
  *)
    printf '%s\n' "Could not validate migration privileges." >&2
    exit 1
    ;;
esac

printf '%s\n' "${status}"
if [[ "${mode}" != "report" && "${status}" != "ok" ]]; then
  printf '%s\n' \
    "Migration boundary is ${status}. Nothing was revoked." \
    >&2
  exit 1
fi
