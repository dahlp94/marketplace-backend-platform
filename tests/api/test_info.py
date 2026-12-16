"""Smoke checks for application import and the versioned API."""

from importlib.metadata import version

from fastapi.testclient import TestClient

from marketplace.core.config import Settings


def _development_app():
    from marketplace.main import create_app

    return create_app(
        Settings(environment="development", debug=False, _env_file=None)
    )


def test_import_exposes_asgi_application() -> None:
    from marketplace.main import app, create_app

    release = version("marketplace-backend-platform")

    assert callable(app)
    assert app.title == "Marketplace Backend Platform"
    assert app.version == release
    assert "/api/v1/info" in app.openapi()["paths"]

    with TestClient(app) as client:
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "service": "marketplace-backend-platform",
        "api_version": "v1",
    }

    separate = create_app(
        Settings(environment="development", debug=False, _env_file=None)
    )
    assert separate is not app


def test_api_info() -> None:
    with TestClient(_development_app()) as client:
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "service": "marketplace-backend-platform",
        "api_version": "v1",
    }


def test_unknown_path_returns_not_found() -> None:
    with TestClient(_development_app()) as client:
        response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


def test_unsupported_method_returns_method_not_allowed() -> None:
    with TestClient(_development_app()) as client:
        response = client.post("/api/v1/info")

    assert response.status_code == 405
    assert response.headers["content-type"].startswith("application/json")
    assert "GET" in response.headers["allow"]
    assert response.json() == {"detail": "Method Not Allowed"}


def test_openapi_and_documentation() -> None:
    with TestClient(_development_app()) as client:
        schema = client.get("/openapi.json")
        docs = client.get("/docs")
        redoc = client.get("/redoc")

    assert schema.status_code == 200
    assert schema.headers["content-type"].startswith("application/json")
    document = schema.json()
    assert document["info"]["title"] == "Marketplace Backend Platform"
    assert document["info"]["version"] == version("marketplace-backend-platform")
    operation = document["paths"]["/api/v1/info"]["get"]
    assert operation["operationId"] == "get_api_info"
    assert operation["tags"] == ["Metadata"]
    response_schema = document["components"]["schemas"]["ApiInfoResponse"]
    assert set(response_schema["required"]) == {"service", "api_version"}
    assert response_schema["properties"]["service"]["type"] == "string"
    assert response_schema["properties"]["api_version"]["type"] == "string"
    assert (
        operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/ApiInfoResponse"
    )

    assert docs.status_code == 200
    assert docs.headers["content-type"].startswith("text/html")
    assert redoc.status_code == 200
    assert redoc.headers["content-type"].startswith("text/html")
