# Marketplace Backend Platform

A production-oriented backend for a multi-seller e-commerce marketplace.

## Project Overview

Marketplace Backend Platform is designed to support transactional e-commerce operations, including customer and seller management, product catalogs, inventory reservation, shopping carts, order processing, simulated payments, and fulfillment.

The project emphasizes transactional correctness, concurrency control, API security, reliability, automated testing, and performance engineering.

## Development Status

Implemented the backend foundation using FastAPI with versioned API routing and typed runtime configuration.

Implemented now:

- Importable ASGI application at `marketplace.main:app`
- Application factory `create_app()` with no startup I/O
- Typed settings in `marketplace.core.config`
- Central API router mounted at `/api/v1`
- `GET /api/v1/info`
- Generated OpenAPI schema, Swagger UI, and ReDoc in development and test
- Configuration and API smoke checks

Planned for later steps:

- Docker and PostgreSQL
- SQLAlchemy and Alembic
- Health and readiness endpoints
- The broader automated test suite, linting, type checking, and CI
- Authentication and authorization
- Customers, sellers, catalog, carts, orders, payments, and inventory
- Redis, Celery, RabbitMQ, and AWS

## Architecture

The application is a modular monolith. HTTP routing lives under `src/marketplace/api`. Runtime configuration lives in `src/marketplace/core`. Application construction lives in `src/marketplace/main.py`.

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
- Pydantic 2.14.4, a direct runtime dependency used for API response models
- Pydantic Settings 2.16.4, a direct runtime dependency for typed configuration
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

`uv sync --locked` installs this project into the environment. Startup reads the application release version from that installed metadata. There is no fallback version in code, and the release version is not an environment variable.

## Configuration

`Settings` validates process configuration before the FastAPI application is constructed. Invalid effective values stop startup. They are not replaced with defaults. Pydantic validates values that were successfully parsed. It does not validate arbitrary dotenv file syntax. python-dotenv, which Pydantic Settings uses to read the file, parses `.env` before that validation runs.

Supported environments are `development`, `test`, and `production`. The default is `development`. A production deployment must explicitly supply the parsed assignment `MARKETPLACE_ENVIRONMENT=production`. Omitting that assignment leaves the process in development, including API documentation routes. A bare key or a malformed dotenv statement does not select production.

| Variable | Accepted values | Default |
| --- | --- | --- |
| `MARKETPLACE_ENVIRONMENT` | `development`, `test`, `production` | `development` |
| `MARKETPLACE_DEBUG` | Pydantic boolean strings: `true`, `false`, `1`, `0`, `yes`, `no`, `on`, `off`, `y`, `n`, `t`, `f` | `false` |

Boolean parsing is case-insensitive. Values such as `maybe` are rejected. `MARKETPLACE_DEBUG=true` is rejected when the environment is `production`.

Create a local file from the example:

```bash
cp .env.example .env
```

`.env` is gitignored. `.env.example` is the tracked template and contains no secrets. Variable names in `.env` are the same `MARKETPLACE_` names.

Resolution order:

1. Arguments passed to `Settings(...)`.
2. Operating-system environment variables.
3. Parsed values in the dotenv file.
4. Model defaults.

`Settings()` loads the default `.env` file from the process working directory. No explicit `_env_file` path is required. `Settings(_env_file=None)` skips the dotenv file. A missing `.env` does not prevent startup when the remaining configuration is valid. The relative path `.env` is resolved from the process working directory, not from the package directory. Parent directories are not searched.

python-dotenv returns an entry when a line has the form `KEY=VALUE`. The value may be empty. `Settings` validates those parsed entries:

- An invalid value raises a validation error. `MARKETPLACE_ENVIRONMENT=` and `MARKETPLACE_DEBUG=` are empty assignments and are rejected. `MARKETPLACE_DEBUG=true` together with `MARKETPLACE_ENVIRONMENT=production` is rejected. The same rules apply to constructor arguments, operating-system variables, and parsed dotenv values.
- An unknown key parsed with a non-empty value in the dedicated dotenv file is rejected. `MARKETPLACE_UNKNOWN=value` and `UNRELATED=value` both raise validation errors. Operating-system variables that do not correspond to a `Settings` field are ignored, including unrelated names and unknown `MARKETPLACE_` names.
- An unknown key parsed with an empty value, such as `MARKETPLACE_UNKNOWN=`, is skipped before the extra-key check. Pydantic Settings treats that empty extra value as absent, so the line alone raises no validation error.

Lines that do not become parsed values stay out of model validation:

- A bare key, with no equals sign, is a key without a value. `MARKETPLACE_ENVIRONMENT` and `MARKETPLACE_UNKNOWN` are both bare keys. python-dotenv emits no parser warning for them. Pydantic Settings does not apply the missing value, so the field keeps an earlier source or the model default. A bare `MARKETPLACE_ENVIRONMENT` leaves the default `development` environment in place when no earlier source set it.
- A malformed statement is omitted, with a parser warning. `MARKETPLACE_ENVIRONMENT production` and an unterminated quoted value such as `MARKETPLACE_ENVIRONMENT="production` are malformed. python-dotenv logs `python-dotenv could not parse statement starting at line N` on the `dotenv.main` logger. That record is a parser warning, not a Pydantic validation error. `Settings` continues with the other parsed configuration.

A production deployment still has to contain the explicit assignment `MARKETPLACE_ENVIRONMENT=production`. A bare key or a malformed statement does not satisfy that requirement.

`docs_enabled` is derived from the environment. It is not its own variable. `development` and `test` serve documentation. `production` does not.

## Run the application

From the repository root:

```bash
uv run --locked uvicorn marketplace.main:app --host 127.0.0.1 --port 8000
```

Importing `marketplace.main` loads settings and builds the application object. It does not listen on a port. Invalid settings raise during that import. Uvicorn is the program that serves HTTP. Stop it with Ctrl+C. Run the command from the directory that contains the `.env` file you intend to load.

For local editing, the same command accepts `--reload`.

## API

| Method | Path | Result |
| --- | --- | --- |
| `GET` | `/api/v1/info` | `200` JSON service description |
| `GET` | `/openapi.json` | OpenAPI schema |
| `GET` | `/docs` | Swagger UI |
| `GET` | `/redoc` | ReDoc |

`/openapi.json`, `/docs`, and `/redoc` are served in development and test. Production returns 404 for them.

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

In `development` and `test`, while the server is running:

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- OpenAPI document: http://127.0.0.1:8000/openapi.json

In `production` those paths, including `/docs/oauth2-redirect`, respond with HTTP 404. Hiding the documentation routes is not authentication or authorization. It only removes the generated documentation endpoints.

FastAPI generates the document from the route declarations when documentation is enabled. There is no separate handwritten API specification.

The application release version in that document comes from the installed project metadata (`0.1.0` in the current `pyproject.toml`). `api_version` in `GET /api/v1/info` stays `v1`. Those are different versions: one identifies this build, and the other identifies the HTTP contract.

## Tests

```bash
uv run --locked pytest
```

Configuration behavior is covered in `tests/core/test_config.py`. Application construction and documentation availability are covered in `tests/test_app.py`. The versioned API contract is covered in `tests/api/test_info.py`.

## Architectural boundaries

The current code owns application construction, typed runtime settings, versioned route registration, one discovery endpoint, and generated API documentation.

Persistence, authentication, and marketplace behavior are outside this step.

## Related Project

This project builds upon domain knowledge developed in [Marketplace Operations Analytics](https://github.com/dahlp94/marketplace-operations-analytics).

Historical Olist data will be kept separate from application-generated transactional records. Synthetic marketplace data will be explicitly documented.
