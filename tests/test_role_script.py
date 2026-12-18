"""Credential-handling and role-check contracts for the PostgreSQL scripts."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROVISION = REPO / "docker" / "postgres" / "init" / "01-create-app-role.sh"
PASSWORD_LIB = REPO / "docker" / "postgres" / "migration-password-file.sh"
DB_ENTRYPOINT = REPO / "docker" / "postgres" / "migration-db-entrypoint.sh"
ALEMBIC_ENTRYPOINT = REPO / "docker" / "alembic" / "migration-entrypoint.sh"
VALIDATOR = REPO / "docker" / "postgres" / "validate-app-role.sh"
MIGRATION_VALIDATOR = REPO / "docker" / "postgres" / "validate-migration-role.sh"
BOUNDARY_VALIDATOR = REPO / "docker" / "postgres" / "validate-migration-boundary.sh"
README = REPO / "README.md"

_PASSWORD_EXPANSIONS = (
    'PGPASSWORD="${APP_DB_PASSWORD}" psql \\',
    "printf '%s' \"${APP_DB_PASSWORD}\" | base64 -w 0 >\"${secret_file}\"",
    "printf '%s' \"${APP_DB_PASSWORD}\" | base64 | tr -d '\\n' >\"${secret_file}\"",
)
_MIGRATION_PASSWORD_EXPANSIONS = (
    'PGPASSWORD="${MARKETPLACE_MIGRATION_DB_PASSWORD}" psql \\',
    'printf \'%s\' "${MARKETPLACE_MIGRATION_DB_PASSWORD}" | base64 -w 0 >"${secret_file}"',
    "printf '%s' \"${MARKETPLACE_MIGRATION_DB_PASSWORD}\" | base64 | tr -d '\\n' >\"${secret_file}\"",
    '[[ -z "${MARKETPLACE_MIGRATION_DB_PASSWORD:-}" ]]',
    '[[ -z "${MARKETPLACE_MIGRATION_DB_PASSWORD//[[:space:]]/}" ]]',
)


def test_shell_scripts_pass_bash_syntax_check() -> None:
    for path in (
        PROVISION,
        PASSWORD_LIB,
        DB_ENTRYPOINT,
        ALEMBIC_ENTRYPOINT,
        VALIDATOR,
        MIGRATION_VALIDATOR,
        BOUNDARY_VALIDATOR,
    ):
        result = subprocess.run(
            ["bash", "-n", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def test_provision_script_does_not_pass_the_password_to_an_external_command() -> None:
    text = PROVISION.read_text(encoding="utf-8")

    assert "grep" not in text
    assert "trap cleanup EXIT" in text
    assert "require_nonblank APP_DB_PASSWORD" in text
    assert "${APP_DB_PASSWORD-}" not in text
    assert "Password authentication for marketplace_app failed." in text
    expansions = [
        line
        for line in text.splitlines()
        if not line.strip().startswith("#") and "${APP_DB_PASSWORD}" in line
    ]
    assert expansions
    for line in expansions:
        assert any(allowed in line for allowed in _PASSWORD_EXPANSIONS), line


def test_migration_password_file_is_loaded_before_role_creation() -> None:
    text = PROVISION.read_text(encoding="utf-8")
    library = PASSWORD_LIB.read_text(encoding="utf-8")
    database = DB_ENTRYPOINT.read_text(encoding="utf-8")
    alembic = ALEMBIC_ENTRYPOINT.read_text(encoding="utf-8")

    assert 'source "${_migration_password_lib}"' in text
    assert text.index("resolve_migration_password_source") < text.index(
        '[[ -z "${MARKETPLACE_MIGRATION_DB_PASSWORD:-}" ]]'
    )
    assert "grep" not in library
    assert "eval" not in library
    assert "install -m 0400 -o postgres -g postgres" in database
    assert "install -m 0400 -o 10001 -g 10001" in alembic
    assert "/run/marketplace/migration_db_password" in database
    assert "/run/marketplace/migration_db_password" in alembic
    assert "uvicorn" in alembic
    for script in (library, database, alembic):
        assert "grep" not in script
        assert "eval " not in script


def test_migration_password_is_not_a_process_argument() -> None:
    text = PROVISION.read_text(encoding="utf-8")
    expansions = [
        line
        for line in text.splitlines()
        if not line.strip().startswith("#") and "${MARKETPLACE_MIGRATION_DB_PASSWORD}" in line
    ]
    assert expansions
    for line in expansions:
        assert any(allowed in line for allowed in _MIGRATION_PASSWORD_EXPANSIONS), line


def _assert_read_only_sql(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for statement in (
        "CREATE ",
        "ALTER ",
        "DROP ",
        "GRANT ",
        "REVOKE ",
        "INSERT ",
        "UPDATE ",
        "DELETE ",
        "TRUNCATE ",
    ):
        assert statement not in text, statement


def test_validator_is_read_only_and_rejects_every_membership() -> None:
    text = VALIDATOR.read_text(encoding="utf-8")

    assert "--require" in text
    assert "pg_auth_members" in text
    assert "membership.member = role.oid" in text
    for statement in (
        "CREATE ",
        "ALTER ",
        "DROP ",
        "GRANT ",
        "REVOKE ",
        "INSERT ",
        "UPDATE ",
        "DELETE ",
        "TRUNCATE ",
    ):
        assert statement not in text
    assert "pg_read_all_data" not in text
    assert "pg_monitor" not in text


def test_migration_validators_are_read_only() -> None:
    role = MIGRATION_VALIDATOR.read_text(encoding="utf-8")
    boundary = BOUNDARY_VALIDATOR.read_text(encoding="utf-8")
    _assert_read_only_sql(MIGRATION_VALIDATOR)
    _assert_read_only_sql(BOUNDARY_VALIDATOR)
    assert "marketplace_migrator" in role
    assert "pg_auth_members" in role
    assert "membership.member = role.oid" in role
    assert "--require" in boundary
    assert "--preflight" in boundary
    assert "Nothing was revoked." in boundary
    assert "alembic_version" in boundary
    assert "defaclnamespace = 0" in boundary
    assert "default-table-privilege" in boundary
    assert "default-sequence-privilege" in boundary
    assert "pg_has_role" in boundary
    assert "'MAINTAIN'" in boundary
    assert "acldefault" in boundary
    assert "datacl" in boundary
    assert "has_database_privilege('marketplace_app', current_database(), 'CREATE')" in boundary
    assert "has_database_privilege('marketplace_migrator', current_database(), 'CREATE')" in boundary
    provision = PROVISION.read_text(encoding="utf-8")
    assert "--preflight" in provision
    assert "\nBEGIN;" in provision
    assert "COMMIT;" in provision


def test_readme_documents_rotation_and_existing_volume_startup() -> None:
    readme = README.read_text(encoding="utf-8")

    assert "\\password marketplace_app" in readme
    assert "ALTER ROLE" not in readme
    assert "A restart does not apply a changed `APP_DB_PASSWORD`." in readme
    assert "up -d --force-recreate" in readme
    assert "where `marketplace_app` has not been provisioned" in readme
    assert "does not wait for `service_healthy`" in readme
    assert "Base64 does not protect the secret." in readme
    assert "pg_isready" in readme
    assert "validate-app-role.sh --require" in readme
    assert "\\password marketplace_migrator" in readme
    assert "compose.migration.yaml" in readme
    assert "compose.alembic.yaml" in readme
    assert "Run one Alembic process at a time." in readme
    assert "API startup does not require the migration role." in readme
