# Marketplace Backend Platform

A production-oriented backend for a multi-seller e-commerce marketplace.

## Project Overview

Marketplace Backend Platform is designed to support transactional e-commerce operations, including customer and seller management, product catalogs, inventory reservation, shopping carts, order processing, simulated payments, and fulfillment.

The project emphasizes transactional correctness, concurrency control, API security, reliability, automated testing, and performance engineering.

## Development Status

Implemented the backend foundation using FastAPI with versioned API routing and typed runtime configuration. Docker Compose runs that process and a PostgreSQL 18 database for local development. The application process does not open a database connection.

Implemented now:

- Importable ASGI application at `marketplace.main:app`
- Application factory `create_app()` with no startup I/O
- Typed settings in `marketplace.core.config`
- Central API router mounted at `/api/v1`
- `GET /api/v1/info`
- Generated OpenAPI schema, Swagger UI, and ReDoc in development and test
- Configuration and API smoke checks
- Multi-stage API image
- Compose services for the API and PostgreSQL, with a named data volume

Planned for later steps:

- SQLAlchemy and Alembic
- Health and readiness endpoints
- The broader automated test suite, linting, type checking, and CI
- Authentication and authorization
- Customers, sellers, catalog, carts, orders, payments, and inventory
- Redis, Celery, RabbitMQ, and AWS

## Architecture

The application is a modular monolith. HTTP routing lives under `src/marketplace/api`. Runtime configuration lives in `src/marketplace/core`. Application construction lives in `src/marketplace/main.py`.

PostgreSQL is the planned system of record. This process does not open a database connection. The Compose database service is local infrastructure only.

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
- Docker Engine with Docker Compose v2, for the local API and PostgreSQL containers
- PostgreSQL 18, as a local database service the application does not yet use

### Development dependencies

- pytest 9.2.0
- httpx 0.29.0, used by FastAPI's `TestClient`

These support the current smoke checks. They are not the full test framework planned for a later step. Starlette 1.10, which FastAPI 0.168.1 installs, warns that `TestClient` should move from `httpx` to `httpx2`. The checks still pass on `httpx`. That replacement is left for the testing step so this change does not add a dependency.

### Planned

- SQLAlchemy
- PostgreSQL access from the application
- Alembic
- Redis
- Celery
- RabbitMQ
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

## Local container infrastructure

Compose runs the same ASGI application in a container and runs PostgreSQL beside it. This infrastructure is for trusted local development. It is not a production deployment: it has no TLS, backups, replicas, or separate application database role, and the API still does not connect to PostgreSQL. The loopback port binding and the unpublished database port are local-development limits. They are not a production network boundary.

### Prerequisites

- Docker Engine with the `docker compose` plugin. Use a currently supported Engine release. [Docker Engine 29](https://docs.docker.com/engine/release-notes/29/) is the supported release line. The newest patch published in those notes is 29.10.1. The Docker Compose v1 `docker-compose` command is not the interface used here.
- A running Docker daemon. `docker info` fails when Docker Desktop is not running. Start Docker Desktop and retry.

`docker version` prints a Client section and a Server section. The Engine version is the `Version` field under `Server` / `Engine`. The client version is the `Version` field under `Client`. Those two versions can differ, so record them separately. Engine 28.0.0 is the minimum release for the localhost publishing behavior described under API from the host. Engine releases older than 28.0.0, including the 25.0 line, predate that behavior. Upgrading Docker Desktop is a host change made outside this repository. These files do not change daemon settings or host networking.

The Dockerfile and Compose file do not set a platform. Docker selects the image that matches the engine architecture. The published tags used here include `linux/amd64` and `linux/arm64` manifests.

The image references are exact version tags: `python:3.13.18-slim-trixie`, `ghcr.io/astral-sh/uv:0.13.7`, and `postgres:18.7-trixie`. Those tags are not immutable digest pins. A publisher can move a tag to a new digest.

### Application image

From the repository root:

```bash
docker build -t marketplace-backend-platform:local .
```

Compose builds the same Dockerfile for the `api` service:

```bash
docker compose --env-file .env.compose build
```

The build uses the repository `uv.lock`, installs dependencies with `uv`, and then installs this project as a non-editable package. The runtime image starts `uvicorn` directly. It does not run `uv sync` or `uv run` on startup, and it does not use reload or extra workers. `uv` stays in the build stage.

### Compose environment

Create a local interpolation file from the example. Do this once, and do not commit the copy:

```bash
cp .env.compose.example .env.compose
```

`.env.compose.example` is tracked. `.env` and `.env.compose` are ignored. The application template `.env.example` is unchanged and still holds only `MARKETPLACE_ENVIRONMENT` and `MARKETPLACE_DEBUG`.

`.env.compose` supplies Compose interpolation. It is not the application dotenv file, and it is not copied into the API image. Pass it explicitly:

```bash
docker compose --env-file .env.compose up --build
```

Compose does not inject every variable from that file into every service. A variable enters a container only when the Compose file references it. The API service receives `MARKETPLACE_ENVIRONMENT=development` and `MARKETPLACE_DEBUG=false`. The database service receives `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. The API service does not receive the PostgreSQL variables.

A shell variable overrides the same name in `--env-file`. An exported `POSTGRES_PASSWORD` in the shell is the value Compose interpolates, including when `.env.compose` contains a different value. Empty values are rejected. `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` must be non-empty or Compose stops with an interpolation error.

`POSTGRES_USER` initializes a database superuser. That role is a local development account. It is not the role a future production application should use. `POSTGRES_PASSWORD` in the example file is `marketplace_local_dev_only`. That value is for a disposable local cluster. It is not a production credential.

PostgreSQL applies `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` when it initializes an empty data directory. Starting the same named volume again does not change the existing cluster. Editing those values in `.env.compose` after the first initialization leaves the old database name, role, and password in place.

The application `.env` file is separate. Application settings keep the precedence described under Configuration. PostgreSQL variables are not part of `Settings`.

### Start, stop, and inspect

Start the API and the database:

```bash
docker compose --env-file .env.compose up --build
```

Start the API when the database service is not running:

```bash
docker compose --env-file .env.compose up --build api
```

The API service does not depend on the database service. `GET /api/v1/info` is served without a database connection. Compose still creates the declared `postgres_data` volume when the project starts, including when only `api` is requested. That volume creation does not start PostgreSQL.

Container status:

```bash
docker compose --env-file .env.compose ps
```

Logs:

```bash
docker compose --env-file .env.compose logs api
docker compose --env-file .env.compose logs db
```

Stop the containers and keep them for a later start:

```bash
docker compose --env-file .env.compose stop
docker compose --env-file .env.compose start
```

`docker compose --env-file .env.compose down` removes the containers and the project network. It leaves the named volume in place, so the next `up` reuses the cluster.

`docker compose --env-file .env.compose down -v` removes the named volume as well. That deletes the local database cluster. Use it only when the data can be discarded. Do not add `-v` to a routine shutdown.

### API from the host

The API container listens on port 8000. Compose publishes that port on the host loopback address only. The mapping stays `127.0.0.1:8000:8000`. PostgreSQL stays unpublished, so the host has no database port.

```bash
curl -i http://127.0.0.1:8000/api/v1/info
```

Docker's [port-publishing documentation](https://docs.docker.com/engine/network/port-publishing/) describes `127.0.0.1` as the host address that limits a published port to the Docker host. Engine 28.0.0 is the minimum version for that documented localhost isolation. In Engine releases older than 28.0.0, hosts on the same Layer 2 segment (for example, hosts connected to the same network switch) can reach ports published to localhost. Linux normally discards a remote packet whose destination is a loopback address. On those older engines, the NAT rule for a published port also matched that packet, so a neighbor on the same L2 segment could address the loopback mapping. Engine 28.0.0 drops packets with a loopback destination that arrive on an interface other than loopback. That change is [moby/moby#49325](https://github.com/moby/moby/pull/49325), tracked from [moby/moby#45610](https://github.com/moby/moby/issues/45610).

This repository does not claim that the current macOS Docker Desktop installation is reachable from another machine. No probe from a neighbor host was run. The engine version says whether the 28.0.0 filtering is present in the daemon. It is not a measurement of this Mac's exposure on the LAN. Docker Desktop runs the engine in a Linux virtual machine and forwards published ports to the Mac, which is a separate path from a Linux host running dockerd directly. On a shared network, use Engine 28.0.0 or newer before treating localhost publishing as isolation, and use a currently supported release (Engine 29) for the daemon itself. Until then, run this stack only on a trusted local development machine.

The development configuration used by Compose serves the generated documentation:

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- OpenAPI document: http://127.0.0.1:8000/openapi.json

`MARKETPLACE_ENVIRONMENT=production` still hides those routes, including `/docs/oauth2-redirect`. Compose does not set production mode.

Inside the Compose network the API hostname is `api`. On the host, use `127.0.0.1:8000`. `127.0.0.1` inside a container is that container, not the host.

### PostgreSQL

The database service uses the official `postgres:18.7-trixie` image, its default entrypoint, and its default initialization. Compose does not publish port 5432. The database is reachable from containers on the Compose network at the hostname `db`, port 5432. There is no host endpoint at `127.0.0.1:5432`. Leaving the port unpublished keeps the local superuser off the host interfaces. The application does not connect to this database yet, so a host port is not required for the API.

The default Compose project name is the directory name, `marketplace-backend-platform`. Its network is `marketplace-backend-platform_default`. A `-p` project name changes that network name.

From another container on that network, `psql` connects with the password. `-w` disables password prompting. When no usable password is available from `PGPASSWORD` or another non-interactive source, authentication fails and `psql` exits. It does not wait for someone to type a password. `-v ON_ERROR_STOP=1` makes a failed statement return a non-zero status.

```bash
docker run --rm --network marketplace-backend-platform_default \
  -e PGPASSWORD \
  postgres:18.7-trixie \
  psql -h db -d marketplace -U marketplace_admin -w -v ON_ERROR_STOP=1 \
  -c "SELECT current_user, current_database();"
```

Export `PGPASSWORD` in the shell before that command. `psql -w` reads that value and does not prompt. An incorrect password is rejected by the server. An unset or empty `PGPASSWORD`, with no other usable credential, makes this command exit non-zero without a prompt. Use the same `-w` and `ON_ERROR_STOP` policy for scripted checks.

A shell inside the database container can use the local socket:

```bash
docker compose --env-file .env.compose exec db \
  psql -d marketplace -U marketplace_admin
```

The official image's generated `pg_hba.conf` treats local sockets and TCP connections from `127.0.0.1` as `trust`, and it requires `scram-sha-256` for other TCP clients. The `exec` command above uses the local socket, so it does not check `POSTGRES_PASSWORD`. A client that connects to the hostname `db` does check the password. An incorrect password is rejected on that path.

The database health check runs `pg_isready` against `127.0.0.1:5432` with the configured user and database. That probe means the server is accepting connections. It does not authenticate.

The named volume `postgres_data` is mounted at `/var/lib/postgresql`. PostgreSQL 18 stores the cluster in a versioned directory under that path. With this image, `PGDATA` is `/var/lib/postgresql/18/docker`. Compose does not override `PGDATA`.

### Troubleshooting

- `docker info` cannot reach the daemon: start Docker Desktop and wait until the engine is running.
- Compose reports that `POSTGRES_DB`, `POSTGRES_USER`, or `POSTGRES_PASSWORD` is missing a value: create `.env.compose` from the example, pass `--env-file .env.compose`, and clear any empty exported shell values that override the file.
- The database stays unhealthy: read `docker compose --env-file .env.compose logs db` and `docker compose --env-file .env.compose ps`. Initialization of a new cluster needs a few seconds. `pg_isready` does not prove that the password is correct.
- Host port 8000 is already in use: another process is bound to `127.0.0.1:8000`. Stop that process, or run this project with a different host port in an uncommitted local override. The committed Compose file publishes `127.0.0.1:8000`.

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
