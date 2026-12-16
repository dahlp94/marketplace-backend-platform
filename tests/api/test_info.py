"""Smoke checks for application import and the versioned API."""

from fastapi.testclient import TestClient

from marketplace.main import app, create_app


def test_import_exposes_asgi_application() -> None:
    application = create_app()

    assert callable(application)
    assert application.title == "Marketplace Backend Platform"
    assert application.version == "0.1.0"
    assert "/api/v1/info" in application.openapi()["paths"]
    assert application is not app


def test_api_info() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "service": "marketplace-backend-platform",
        "api_version": "v1",
    }


def test_unknown_path_returns_not_found() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


def test_unsupported_method_returns_method_not_allowed() -> None:
    with TestClient(app) as client:
        response = client.post("/api/v1/info")

    assert response.status_code == 405
    assert response.headers["content-type"].startswith("application/json")
    assert "GET" in response.headers["allow"]
    assert response.json() == {"detail": "Method Not Allowed"}


def test_openapi_and_documentation() -> None:
    with TestClient(app) as client:
        schema = client.get("/openapi.json")
        docs = client.get("/docs")
        redoc = client.get("/redoc")

    assert schema.status_code == 200
    assert schema.headers["content-type"].startswith("application/json")
    document = schema.json()
    assert document["info"]["title"] == "Marketplace Backend Platform"
    assert document["info"]["version"] == "0.1.0"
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
