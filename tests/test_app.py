"""Tests for application construction and environment-specific HTTP behavior."""

import os
import subprocess
import sys
from importlib.metadata import version

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from marketplace.core.config import Settings
from tests.support import (
    database_settings_kwargs,
    production_database_env,
    production_settings,
)

_INFO_PAYLOAD = {
    "service": "marketplace-backend-platform",
    "api_version": "v1",
}
_DOCUMENTATION_PATHS = ("/docs", "/redoc", "/openapi.json")


def _child_env(**overrides: str) -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.casefold().startswith("marketplace_")
    }
    environment.update(overrides)
    return environment


def test_create_app_loads_runtime_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from marketplace.main import create_app

    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "test")
    monkeypatch.setenv("MARKETPLACE_DEBUG", "on")

    application = create_app()

    assert application.state.settings.environment == "test"
    assert application.state.settings.debug is True
    assert application.debug is True


def test_create_app_uses_supplied_settings_without_reloading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    settings = Settings(environment="development", debug=False, _env_file=None)
    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "production")
    monkeypatch.setenv("MARKETPLACE_DEBUG", "true")

    application = create_app(settings)

    assert application.state.settings is settings
    assert application.state.settings.environment == "development"
    assert application.debug is False


def test_create_app_builds_independent_applications() -> None:
    from marketplace.main import create_app

    development = create_app(Settings(environment="development", _env_file=None))
    production = create_app(production_settings())

    assert development is not production
    assert development.state.settings is not production.state.settings
    assert development.state.settings.environment == "development"
    assert production.state.settings.environment == "production"

    with TestClient(development) as client:
        assert client.get("/docs").status_code == 200


def test_default_factory_calls_are_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "development")
    first = create_app()
    first_settings = first.state.settings

    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "production")
    for name, value in production_database_env().items():
        monkeypatch.setenv(name, value)
    second = create_app()

    assert first is not second
    assert first.state.settings is first_settings
    assert first.state.settings is not second.state.settings
    assert first.state.settings.environment == "development"
    assert second.state.settings.environment == "production"

    with TestClient(first) as client:
        for path in _DOCUMENTATION_PATHS:
            assert client.get(path).status_code == 200
    with TestClient(second) as client:
        for path in _DOCUMENTATION_PATHS:
            assert client.get(path).status_code == 404

    assert first.state.settings is first_settings
    assert first.state.settings.environment == "development"


@pytest.mark.parametrize(
    ("environment", "debug"),
    [
        ("development", False),
        ("development", True),
        ("test", True),
        ("production", False),
    ],
)
def test_fastapi_debug_matches_settings(environment: str, debug: bool) -> None:
    from marketplace.main import create_app

    kwargs: dict[str, object] = {
        "environment": environment,
        "debug": debug,
        "_env_file": None,
    }
    if environment == "production":
        kwargs.update(database_settings_kwargs())
    application = create_app(Settings(**kwargs))

    assert application.debug is debug


@pytest.mark.parametrize("environment", ["development", "test"])
def test_documentation_routes_are_exposed(environment: str) -> None:
    from marketplace.main import create_app

    application = create_app(Settings(environment=environment, _env_file=None))

    with TestClient(application) as client:
        for path in _DOCUMENTATION_PATHS:
            response = client.get(path)
            assert response.status_code == 200


def test_production_hides_documentation_routes() -> None:
    from marketplace.main import create_app

    application = create_app(production_settings())

    with TestClient(application) as client:
        for path in (*_DOCUMENTATION_PATHS, "/docs/oauth2-redirect"):
            response = client.get(path)
            assert response.status_code == 404


@pytest.mark.parametrize("environment", ["development", "test", "production"])
def test_info_payload_is_stable_across_environments(environment: str) -> None:
    from marketplace.main import create_app

    if environment == "production":
        application = create_app(production_settings())
    else:
        application = create_app(Settings(environment=environment, _env_file=None))

    with TestClient(application) as client:
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.json() == _INFO_PAYLOAD


def test_release_version_matches_installed_metadata() -> None:
    from marketplace.main import create_app

    expected = version("marketplace-backend-platform")
    application = create_app(Settings(environment="development", _env_file=None))

    assert application.version == expected
    with TestClient(application) as client:
        document = client.get("/openapi.json").json()
    assert document["info"]["version"] == expected

    production = create_app(production_settings())
    assert production.version == expected


def test_invalid_runtime_configuration_prevents_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from marketplace.main import create_app

    monkeypatch.setenv("MARKETPLACE_ENVIRONMENT", "production")
    monkeypatch.setenv("MARKETPLACE_DEBUG", "true")

    with pytest.raises(ValidationError):
        create_app()


def test_entrypoint_imports_with_valid_configuration(tmp_path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from marketplace.main import app; print(app.state.settings.environment)",
        ],
        cwd=tmp_path,
        env=_child_env(MARKETPLACE_ENVIRONMENT="test"),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "test"


def test_entrypoint_fails_when_configuration_is_invalid(tmp_path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import marketplace.main"],
        cwd=tmp_path,
        env=_child_env(
            MARKETPLACE_ENVIRONMENT="production",
            MARKETPLACE_DEBUG="true",
        ),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "debug must be false when environment is production" in result.stderr


def test_entrypoint_fails_when_production_database_is_missing(tmp_path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import marketplace.main"],
        cwd=tmp_path,
        env=_child_env(MARKETPLACE_ENVIRONMENT="production"),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "production requires complete database configuration" in result.stderr
