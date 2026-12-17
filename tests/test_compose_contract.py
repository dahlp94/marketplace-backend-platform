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
    assert "condition: service_healthy" in api
    assert '"127.0.0.1:8000:8000"' in api
    assert "postgres:18.7-trixie" in database
    assert "APP_DB_PASSWORD" in database
    assert "POSTGRES_PASSWORD" in database
    assert "/docker-entrypoint-initdb.d/01-create-app-role.sh:ro" in database
    assert "/usr/local/bin/validate-app-role.sh:ro" in database
    assert "pg_isready -h 127.0.0.1 -p 5432" in database
    assert "/usr/local/bin/validate-app-role.sh --require" in database
    assert "5432:5432" not in text
    assert "0.0.0.0:5432" not in text
