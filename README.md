# Marketplace Backend Platform

A production-oriented backend for a multi-seller e-commerce marketplace.

## Project Overview

Marketplace Backend Platform is designed to support transactional e-commerce operations, including customer and seller management, product catalogs, inventory reservation, shopping carts, order processing, simulated payments, and fulfillment.

The project emphasizes transactional correctness, concurrency control, API security, reliability, automated testing, and performance engineering.

## Development Status

Implemented the backend foundation using FastAPI with versioned API routing.

Implemented now:

- Importable ASGI application at `marketplace.main:app`
- Application factory `create_app()` with no startup I/O
- Central API router mounted at `/api/v1`
- `GET /api/v1/info`
- Generated OpenAPI schema, Swagger UI, and ReDoc
- Smoke checks in `tests/api/test_info.py`

Planned for later steps:

- Typed environment configuration
- Docker and PostgreSQL
- SQLAlchemy and Alembic
- Health and readiness endpoints
- The broader automated test suite, linting, type checking, and CI
- Authentication and authorization
- Customers, sellers, catalog, carts, orders, payments, and inventory
- Redis, Celery, RabbitMQ, and AWS

## Architecture

The application is a modular monolith. HTTP routing lives under `src/marketplace/api`. Application construction lives in `src/marketplace/main.py`.

PostgreSQL is the planned system of record. This process does not open a database connection.

A request is handled as follows:

1. Uvicorn accepts the TCP connection and calls the FastAPI application through ASGI.
2. FastAPI matches the method and path against routes on the central API router.
3. `GET /api/v1/info` returns an `ApiInfoResponse`, which FastAPI serializes to JSON.

`/api/v1` is applied once, where the router is mounted. Endpoint functions declare paths relative to that prefix. Future domain routers should be included on `api_router` in `src/marketplace/api/router.py`.

## Technology Stack

### Current

- Python 3.13
- uv
- FastAPI 0.168.1
- Uvicorn 0.58.0
- Pydantic 2.14.4, a direct runtime dependency used for the API info response model
- Git

### Development dependencies

- pytest 9.2.0
- httpx 0.29.0, used by FastAPI's `TestClient`

These support the current smoke checks. They are not the full test framework planned for a later step. Starlette 1.10, which FastAPI 0.168.1 installs, warns that `TestClient` should move from `httpx` to `httpx2`. The checks still pass on `httpx`. That replacement is left for the testing step so this change does not add a dependency.

### Planned

- SQLAlchemy
- PostgreSQL
- Alembic
- Redis
- Celery
- RabbitMQ
- Docker
- GitHub Actions
- AWS
- Terraform

## Development Setup

Prerequisites:

- Git
- uv
- Python 3.13, managed through uv

```bash
uv python install 3.13
uv sync --locked
```

`uv sync --locked` installs the runtime and development dependencies pinned in `uv.lock`. Change dependencies with `uv add` or `uv add --dev`. Those commands update `uv.lock`. Do not edit the lockfile by hand.

Confirm the lockfile matches `pyproject.toml`:

```bash
uv lock --check
```

Verify package installation:

```bash
uv run --locked python -c "import marketplace; print(marketplace.__file__)"
```

## Run the application

From the repository root:

```bash
uv run --locked uvicorn marketplace.main:app --host 127.0.0.1 --port 8000
```

Importing `marketplace.main` builds the application object. It does not listen on a port. Uvicorn is the program that serves HTTP. Stop it with Ctrl+C.

For local editing, the same command accepts `--reload`.

## API

| Method | Path | Result |
| --- | --- | --- |
| `GET` | `/api/v1/info` | `200` JSON service description |
| `GET` | `/openapi.json` | OpenAPI schema |
| `GET` | `/docs` | Swagger UI |
| `GET` | `/redoc` | ReDoc |

### API information

```bash
curl -i http://127.0.0.1:8000/api/v1/info
```

```http
HTTP/1.1 200 OK
content-type: application/json

{"service":"marketplace-backend-platform","api_version":"v1"}
```

An unknown path returns `404` and `{"detail":"Not Found"}`. A method other than `GET` on `/api/v1/info` returns `405` and `{"detail":"Method Not Allowed"}`.

### Documentation

While the server is running:

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- OpenAPI document: http://127.0.0.1:8000/openapi.json

FastAPI generates the document from the route declarations. There is no separate handwritten API specification.

## Smoke checks

```bash
uv run --locked pytest tests/api/test_info.py
```

## Architectural boundaries

The current code owns application construction, versioned route registration, one discovery endpoint, and generated API documentation.

Settings, persistence, authentication, and marketplace behavior are outside this step.

## Related Project

This project builds upon domain knowledge developed in [Marketplace Operations Analytics](https://github.com/dahlp94/marketplace-operations-analytics).

Historical Olist data will be kept separate from application-generated transactional records. Synthetic marketplace data will be explicitly documented.
