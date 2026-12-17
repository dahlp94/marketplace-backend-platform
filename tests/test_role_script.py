"""Credential-handling and role-check contracts for the PostgreSQL scripts."""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROVISION = REPO / "docker" / "postgres" / "init" / "01-create-app-role.sh"
VALIDATOR = REPO / "docker" / "postgres" / "validate-app-role.sh"
README = REPO / "README.md"

_PASSWORD_EXPANSIONS = (
    'PGPASSWORD="${APP_DB_PASSWORD}" psql \\',
    "printf '%s' \"${APP_DB_PASSWORD}\" | base64 -w 0 >\"${secret_file}\"",
    "printf '%s' \"${APP_DB_PASSWORD}\" | base64 | tr -d '\\n' >\"${secret_file}\"",
)


def test_shell_scripts_pass_bash_syntax_check() -> None:
    for path in (PROVISION, VALIDATOR):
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
