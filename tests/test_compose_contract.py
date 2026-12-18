"""Static checks for the local Compose database contract."""

from pathlib import Path


def test_compose_file_keeps_the_application_role_separate() -> None:
    compose_file = Path(__file__).resolve().parents[1] / "compose.yaml"
    text = compose_file.read_text(encoding="utf-8")
    api, database = text.split("\n  db:\n", maxsplit=1)

    assert "services:" in text
    assert "\n  api:\n" in text
    assert "marketplace_app" in api
    assert "MARKETPLACE_DB_HOST: db" in api
    assert 'MARKETPLACE_DB_PORT: "5432"' in api
    assert "APP_DB_PASSWORD" in api
    assert "POSTGRES_PASSWORD" not in api
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD" not in api
    assert "MARKETPLACE_MIGRATION_DB_USER" not in api
    assert "env_file" not in api
    assert "condition: service_healthy" in api
    assert '"127.0.0.1:8000:8000"' in api
    assert "postgres:18.7-trixie" in database
    assert "APP_DB_PASSWORD" in database
    assert "POSTGRES_PASSWORD" in database
    assert "/docker-entrypoint-initdb.d/01-create-app-role.sh:ro" in database
    assert "/usr/local/bin/migration-password-file.sh:ro" in database
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD_FILE" not in text
    assert "\nsecrets:" not in text
    assert "/usr/local/bin/validate-app-role.sh:ro" in database
    assert "/usr/local/bin/validate-migration-role.sh:ro" in database
    assert "/usr/local/bin/validate-migration-boundary.sh:ro" in database
    assert "pg_isready -h 127.0.0.1 -p 5432" in database
    assert "/usr/local/bin/validate-app-role.sh --require" in database
    healthcheck = database.split("healthcheck:", 1)[1]
    assert "validate-migration" not in healthcheck
    assert "5432:5432" not in text
    assert "0.0.0.0:5432" not in text

    root = Path(__file__).resolve().parents[1]
    migration = (root / "compose.migration.yaml").read_text(encoding="utf-8")
    alembic = (root / "compose.alembic.yaml").read_text(encoding="utf-8")
    assert "services:" in migration
    assert "\n  db:\n" in migration
    assert "\n  api:\n" not in migration
    assert "env_file:" not in migration
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD:" not in migration
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD=" not in migration
    assert "MARKETPLACE_MIGRATION_DB_USER: marketplace_migrator" in migration
    assert (
        "MARKETPLACE_MIGRATION_DB_PASSWORD_FILE: /run/marketplace/migration_db_password"
        in migration
    )
    assert ".secrets/marketplace_migration_db_password" in migration
    assert "migration-db-entrypoint.sh" in migration
    assert 'command: ["postgres"]' in migration
    assert "\n  api:\n" in alembic
    assert "\n  db:\n" not in alembic
    assert "env_file:" not in alembic
    assert 'user: "0:0"' in alembic
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD:" not in alembic
    assert "MARKETPLACE_MIGRATION_DB_PASSWORD=" not in alembic
    assert (
        "MARKETPLACE_MIGRATION_DB_PASSWORD_FILE: /run/marketplace/migration_db_password"
        in alembic
    )
    assert ".secrets/marketplace_migration_db_password" in alembic
    assert "migration-entrypoint.sh" in alembic
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY --from=builder --chown=root:root /build/pyproject.toml /home/marketplace/pyproject.toml" in dockerfile
    assert "ALEMBIC_CONFIG=/home/marketplace/pyproject.toml" in dockerfile
    assert "USER marketplace" in dockerfile
