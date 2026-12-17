# Marketplace Backend Platform

A production-oriented backend for a multi-seller e-commerce marketplace.

## Project Overview

Marketplace Backend Platform is designed to support transactional e-commerce operations, including customer and seller management, product catalogs, inventory reservation, shopping carts, order processing, simulated payments, and fulfillment.

The project emphasizes transactional correctness, concurrency control, API security, reliability, automated testing, and performance engineering.

## Development Status

Implemented the backend foundation using FastAPI with versioned API routing, typed runtime configuration, and synchronous PostgreSQL access through SQLAlchemy and psycopg. Docker Compose runs that process and a PostgreSQL 18 database for local development. The application opens a connection only when a request uses a database session. It does not connect while handling `GET /api/v1/info`.

Implemented now:

- Importable ASGI application at `marketplace.main:app`
- Application factory `create_app()`; database resources are created in the ASGI lifespan and are not contacted during construction
- Typed settings in `marketplace.core.config`, including optional database settings
- Synchronous SQLAlchemy engine and session factory in `marketplace.core.database`
- Request-local session dependency in `marketplace.api.dependencies`
- Central API router mounted at `/api/v1`
- `GET /api/v1/info`, which does not use the database
- Generated OpenAPI schema, Swagger UI, and ReDoc in development and test
- Configuration, lifecycle, and API checks
- Multi-stage API image
- Compose services for the API and PostgreSQL, with a named data volume and a separate `marketplace_app` login

Planned for later steps:

- Alembic
- Health and readiness endpoints
- The broader automated test suite, linting, type checking, and CI
- Authentication and authorization
- Customers, sellers, catalog, carts, orders, payments, and inventory
- Redis, Celery, RabbitMQ, and AWS

## Architecture

The application is a modular monolith. HTTP routing lives under `src/marketplace/api`. Runtime configuration and database infrastructure live in `src/marketplace/core`. Application construction lives in `src/marketplace/main.py`.

PostgreSQL is the system of record for later marketplace data. This step connects with SQLAlchemy's synchronous psycopg dialect. It does not define business tables or migrations. The Compose database service is local infrastructure only.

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
- SQLAlchemy 2.1.10, a direct runtime dependency for synchronous engines and sessions
- psycopg 3.3.10 with the `binary` extra, the PostgreSQL driver
- Git
- Docker Engine with Docker Compose v2, for the local API and PostgreSQL containers
- PostgreSQL 18, as the local database service

### Development dependencies

- pytest 9.2.0
- httpx 0.29.0, used by FastAPI's `TestClient`

These support the current smoke checks. They are not the full test framework planned for a later step. Starlette 1.10, which FastAPI 0.168.1 installs, warns that `TestClient` should move from `httpx` to `httpx2`. The checks still pass on `httpx`. That replacement is left for the testing step so this change does not add a dependency.

### Planned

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

### Database settings

| Variable | Required | Default |
| --- | --- | --- |
| `MARKETPLACE_DB_HOST` | When any database setting is set, and always in production | unset |
| `MARKETPLACE_DB_PORT` | No. Must be an integer from 1 through 65535 when set | `5432` when the other database fields are complete |
| `MARKETPLACE_DB_NAME` | When any database setting is set, and always in production | unset |
| `MARKETPLACE_DB_USER` | When any database setting is set, and always in production | unset |
| `MARKETPLACE_DB_PASSWORD` | When any database setting is set, and always in production | unset |

Development and test may omit every database variable. The copied `.env.example` does that, so a host process can start without PostgreSQL. Production requires host, database name, username, and password. A partial set is rejected, including a port with no other database fields. Empty and whitespace-only required values are rejected. A NUL character is rejected. A password may contain leading or trailing whitespace when it also contains a non-whitespace character; that value is kept exactly.

`Settings` stores the password as a Pydantic `SecretStr`. Ordinary `repr`, string conversion, and JSON serialization show `**********` instead of the password. `hide_input_in_errors=True` keeps parsed inputs out of printed validation errors. `SecretStr` does not encrypt the password. Code that calls `get_secret_value()`, a database log, or a structured exception object can still expose it. The application does not log the password or a rendered connection string.

The host and the Compose network use different addresses. A process on the host would use a published hostname such as `localhost`, but Compose does not publish port 5432, so the host cannot reach the Compose database. The API container uses `MARKETPLACE_DB_HOST=db`, which is the database service name on the Compose network. Do not put `POSTGRES_*` variables in the application `.env` file. Unknown keys in that file are rejected.

## Run the application

From the repository root:

```bash
uv run --locked uvicorn marketplace.main:app --host 127.0.0.1 --port 8000
```

Importing `marketplace.main` loads settings and builds the application object. It does not listen on a port. Invalid settings raise during that import. Uvicorn is the program that serves HTTP. Stop it with Ctrl+C. Run the command from the directory that contains the `.env` file you intend to load.

For local editing, the same command accepts `--reload`.

## Local container infrastructure

Compose runs the same ASGI application in a container and runs PostgreSQL beside it. This infrastructure is for trusted local development. It is not a production deployment: it has no TLS, backups, or replicas. The database login used by the API is separate from the bootstrap superuser, but the cluster still trusts local sockets and the published example passwords are local-only values. The loopback API binding and the unpublished database port are local-development limits. They are not a production network boundary.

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

`.env.compose.example` is tracked. `.env` and `.env.compose` are ignored. `.env.example` is the application template. Its database lines are comments, so copying it still starts development without a database. It does not contain `POSTGRES_*` variables.

`.env.compose` supplies Compose interpolation. It is not the application dotenv file, and it is not copied into the API image. Pass it explicitly:

```bash
docker compose --env-file .env.compose up --build
```

Compose does not inject every variable from that file into every service. A variable enters a container only when the Compose file references it. The API service receives `MARKETPLACE_ENVIRONMENT=development`, `MARKETPLACE_DEBUG=false`, `MARKETPLACE_DB_HOST=db`, `MARKETPLACE_DB_PORT=5432`, `MARKETPLACE_DB_NAME` from `POSTGRES_DB`, `MARKETPLACE_DB_USER=marketplace_app`, and `MARKETPLACE_DB_PASSWORD` from `APP_DB_PASSWORD`. The database service receives `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `APP_DB_PASSWORD`. The API service does not receive `POSTGRES_PASSWORD`.

A shell variable overrides the same name in `--env-file`. An exported `POSTGRES_PASSWORD` in the shell is the value Compose interpolates, including when `.env.compose` contains a different value. Empty values are rejected. `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `APP_DB_PASSWORD` must be non-empty or Compose stops with an interpolation error.

`POSTGRES_USER` initializes a database superuser. That role is a local bootstrap account. The API connects as `marketplace_app`, not as that superuser. `POSTGRES_PASSWORD` in the example file is `marketplace_local_dev_only`, and `APP_DB_PASSWORD` is `marketplace_app_local_dev_only`. Both values are for a disposable local cluster. They are not production credentials.

PostgreSQL applies `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` when it initializes an empty data directory. Starting the same named volume again does not change the existing cluster. Editing those values in `.env.compose` after the first initialization leaves the old database name, bootstrap role, and bootstrap password in place. Editing `APP_DB_PASSWORD` changes only the file Compose reads the next time it creates a container. It does not change the password stored for `marketplace_app`, and `docker compose restart` does not apply the new value to a container that already exists. See the provisioning and password sections below.

The application `.env` file is separate. Application settings keep the precedence described under Configuration. `POSTGRES_*` names are not `Settings` fields.

### Start, stop, and inspect

Start the API and the database:

```bash
docker compose --env-file .env.compose up --build
```

`docker compose --env-file .env.compose up --build api` also starts `db`. The API waits until the database service is healthy. The healthcheck command is `pg_isready` and then the read-only role validator. `pg_isready` only reports that the server accepts connections. The validator exits successfully only when `marketplace_app` matches the application login. It does not authenticate, and it does not prove that `APP_DB_PASSWORD` matches the stored password. Compose will not start the API while that command fails, including when an existing volume has a missing or conflicting application role. The API process still does not connect during startup. `GET /api/v1/info` does not use the database, so a successful info response is not evidence that PostgreSQL accepted the application password. A healthy dependency does not mean PostgreSQL will remain available.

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

The database service uses the official `postgres:18.7-trixie` image and its default entrypoint. Compose does not publish port 5432. Containers on the Compose network reach it at the hostname `db`, port 5432. There is no host endpoint at `127.0.0.1:5432`. The API container uses that hostname. A process on the host does not.

The bootstrap superuser comes from `POSTGRES_USER`. The API uses the separate login `marketplace_app`. On a new data directory, `docker/postgres/init/01-create-app-role.sh` runs from `/docker-entrypoint-initdb.d`. The file is mounted read-only and must stay executable so the image runs it with Bash. The role is `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, and `NOBYPASSRLS`. It does not own the database and has no membership in another role. The script grants `CONNECT` on the application database. It does not create schemas, business tables, or a migration role.

The official image runs scripts in `/docker-entrypoint-initdb.d` only when the data directory is empty. An existing volume does not run `01-create-app-role.sh` again.

The database healthcheck is one shell command: `pg_isready` against `127.0.0.1:5432`, then `/usr/local/bin/validate-app-role.sh --require`. Compose reports `service_healthy` only when that command exits 0. The API service uses `depends_on` with `condition: service_healthy`, so it does not start while the command fails. `pg_isready` does not authenticate and does not inspect roles. The validator is the same read-only check the provisioning script uses. It exits 0 only when `marketplace_app` can log in, is not a superuser, cannot create databases or roles, is not a replication role, cannot bypass row-level security, does not own the application database, and has no explicit membership in another role. A membership is rejected even when the privileged role is reached only through an intermediate role. The validator does not revoke memberships, change passwords, rotate credentials, or delete data. It does not check `APP_DB_PASSWORD`.

On a new volume, the initialization script creates a compatible role before the server is left running, so the healthcheck can pass and the API can start.

On an existing volume where `marketplace_app` has not been provisioned, the server can accept connections while the role check still fails. The database service does not become healthy, and Compose does not start the API. `docker compose exec` does not wait for `service_healthy`, so provision the role while the database container is running and the service is not yet healthy:

```bash
docker compose --env-file .env.compose exec -T db \
  /docker-entrypoint-initdb.d/01-create-app-role.sh
```

The database container already has `APP_DB_PASSWORD`. If the role is absent, the script creates it and grants `CONNECT`. If the role already has the required attributes and no memberships, the script leaves the stored password unchanged and checks `APP_DB_PASSWORD` with a TCP login to a non-loopback address. Local sockets and `127.0.0.1` are `trust` in the image's `pg_hba.conf`, so they are not used as proof of the password. If that login fails, the script prints a fixed authentication message and does not forward client stderr. If the role conflicts, the script exits without changing the role, its password, its memberships, or database ownership. Neither failure asks for the volume to be removed. Existing rows stay in place. After a successful provision, the next healthcheck can pass. Start the API with `docker compose --env-file .env.compose up -d`, or leave an earlier `up` running so it proceeds when the service becomes healthy.

The script rejects an empty credential and rejects `POSTGRES_USER=marketplace_app`. It does not echo the password or pass it as a process argument. To create a missing role, it writes the password to a mode `0600` temporary file and removes that file when the script exits, including when creation fails. Base64 is a transfer encoding so the value can contain characters that a raw text copy would mishandle. Base64 does not protect the secret. `psql` loads the file with client-side `\copy` and quotes the value with `format(%L)`. Creation errors that might quote the statement are discarded. `psql` runs with `-w` and `ON_ERROR_STOP=1`.

### Changing the application password

These steps are different operations:

- Editing `APP_DB_PASSWORD` in `.env.compose` changes the file Compose interpolates the next time it creates a container. It does not change a running container's environment, and it does not change the password stored in PostgreSQL.
- `docker compose --env-file .env.compose restart` starts the existing containers again. They keep the environment they were created with. A restart does not apply a changed `APP_DB_PASSWORD`.
- Recreating containers applies the current environment file. `docker compose --env-file .env.compose up -d --force-recreate` replaces the API and database containers and keeps the named volume. Recreation does not, by itself, change the password stored for `marketplace_app`.
- Changing the stored password is a PostgreSQL operation. Do it in an interactive `psql` session as the bootstrap user. Do not put the new password in a SQL statement, and do not pass it on a `docker exec` command line.

```bash
docker compose --env-file .env.compose exec db \
  psql -d marketplace -U marketplace_admin
```

```
\password marketplace_app
```

`\password` prompts for the new password. Then set `APP_DB_PASSWORD` in `.env.compose` to that same password and recreate the containers that receive it. The API receives it as `MARKETPLACE_DB_PASSWORD`. The database service receives `APP_DB_PASSWORD` for a later provisioning run.

```bash
docker compose --env-file .env.compose up -d --force-recreate
```

Do not add `-v`. The volume and its rows stay in place.

### Engine, pool, and sessions

`create_app()` stores settings and registers a lifespan. It does not open a socket or a database connection. When the lifespan starts, a configured application builds one SQLAlchemy engine and one `sessionmaker` on a worker thread. An unconfigured application records that no database is enabled. Startup does not run `SELECT 1` and does not retry. Shutdown calls `Engine.dispose()` and clears the application reference. The next lifespan builds a new engine. Two application instances do not share an engine.

The engine uses the `postgresql+psycopg` URL built by `URL.create()`. The password is not concatenated into a connection string. The initial pool is SQLAlchemy's `QueuePool`: `pool_size=5`, `max_overflow=5`, `pool_timeout=10`, `pool_pre_ping=True`, and `connect_args={"connect_timeout": 5}`. `echo` is false and `hide_parameters` is true. Recycling and isolation stay at the driver and server defaults. Those pool values are not environment variables. psycopg's own pool is not used.

`pool_pre_ping` checks a pooled connection before it is reused, which recovers a connection whose backend was terminated. It does not make a stopped database available. A request that needs a session fails until PostgreSQL accepts a new connection. The info route does not take a session, so it can succeed while the database is down.

The session dependency creates one synchronous `Session` for each use and closes it before the response is sent. It does not commit. The caller commits a successful write before returning, or rolls the session back. An exception leaves the dependency, and closing the session ends uncommitted work and returns the connection to the pool. One session is not used concurrently across requests, threads, or tasks. Database work belongs in a synchronous path operation. An `async def` path operation must not call blocking session methods on the event loop. Streaming and background work need a lifetime managed for that work; this dependency closes the session before the response body is transmitted.

The `psycopg[binary]` extra installs prebuilt libpq wheels for CPython 3.13 on Intel macOS, Linux amd64, and Linux arm64. The API image does not install system libpq or a compiler. The trade-off is a larger wheel and a libpq build chosen by the psycopg project rather than the base image. The pure-Python implementation is not the one installed when the binary wheel is available.

### PostgreSQL clients

The default Compose project name is the directory name, `marketplace-backend-platform`. Its network is `marketplace-backend-platform_default`. A `-p` project name changes that network name.

From another container on that network, `psql` connects with the password. `-w` disables password prompting. When no usable password is available from `PGPASSWORD` or another non-interactive source, authentication fails and `psql` exits. It does not wait for someone to type a password. `-v ON_ERROR_STOP=1` makes a failed statement return a non-zero status.

```bash
PGPASSWORD="$APP_DB_PASSWORD" docker run --rm --network marketplace-backend-platform_default \
  -e PGPASSWORD \
  postgres:18.7-trixie \
  psql -h db -d marketplace -U marketplace_app -w -v ON_ERROR_STOP=1 \
  -c "SELECT current_user, current_database();"
```

`APP_DB_PASSWORD` is the application login password. `psql -w` reads `PGPASSWORD` and does not prompt. An incorrect password is rejected by the server. An unset or empty `PGPASSWORD`, with no other usable credential, makes this command exit non-zero without a prompt. Use the same `-w` and `ON_ERROR_STOP` policy for scripted checks. The bootstrap superuser is `marketplace_admin`; that check uses `POSTGRES_PASSWORD` and is not the login the API uses.

A shell inside the database container can use the local socket:

```bash
docker compose --env-file .env.compose exec db \
  psql -d marketplace -U marketplace_admin
```

The official image's generated `pg_hba.conf` treats local sockets and TCP connections from `127.0.0.1` as `trust`, and it requires `scram-sha-256` for other TCP clients. The `exec` command above uses the local socket, so it does not check `POSTGRES_PASSWORD`. A client that connects to the hostname `db` does check the password. An incorrect password is rejected on that path.

The database healthcheck runs `pg_isready` against `127.0.0.1:5432` and then the read-only role validator. `pg_isready` means the server is accepting connections. The validator means the application role is compatible. Neither step authenticates `APP_DB_PASSWORD`. `service_healthy` is that combined result, and it is what the API waits for.

The named volume `postgres_data` is mounted at `/var/lib/postgresql`. PostgreSQL 18 stores the cluster in a versioned directory under that path. With this image, `PGDATA` is `/var/lib/postgresql/18/docker`. Compose does not override `PGDATA`.

### Troubleshooting

- `docker info` cannot reach the daemon: start Docker Desktop and wait until the engine is running.
- Compose reports that `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, or `APP_DB_PASSWORD` is missing a value: create `.env.compose` from the example, pass `--env-file .env.compose`, and clear any empty exported shell values that override the file.
- The database stays unhealthy: read `docker compose --env-file .env.compose logs db` and `docker compose --env-file .env.compose ps`. Initialization of a new cluster needs a few seconds. An existing volume whose application role is missing or conflicting stays unhealthy until that role is provisioned or reconciled by hand. `pg_isready` can succeed in that state. `exec` of the provisioning script does not wait for the healthcheck. The healthcheck does not prove that the password is correct.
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

That response does not show that PostgreSQL accepted the application login. An unknown path returns `404` and `{"detail":"Not Found"}`. A method other than `GET` on `/api/v1/info` returns `405` and `{"detail":"Method Not Allowed"}`.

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
uv lock --check
uv sync --locked
uv pip check
uv run --locked python -m pytest -q
```

The default pytest command does not need Docker or PostgreSQL. Integration tests are skipped unless `MARKETPLACE_RUN_DB_INTEGRATION=1`. Configuration behavior is covered in `tests/core/test_config.py` and `tests/core/test_database_config.py`. Engine and session construction are covered in `tests/core/test_database.py`. Lifespan and dependency behavior are covered in `tests/test_database_lifecycle.py`. Application construction is covered in `tests/test_app.py`. The versioned API contract is covered in `tests/api/test_info.py`.

The opt-in PostgreSQL checks use disposable Compose projects and containers named with the prefix `marketplace-dbtest-`. They do not remove other projects, containers, or volumes. Build the local image first, from the repository root:

```bash
docker build -t marketplace-backend-platform:local .
MARKETPLACE_RUN_DB_INTEGRATION=1 uv run --locked python -m pytest -q tests/integration
```

Those checks connect over a Docker network, not through a published host port and not only through the database container's local socket. They cover authentication, role attributes, explicit commit and rollback, rollback when a session closes, pool reuse and checkout timeout, stale-connection recovery, a fresh initialization, provisioning an existing cluster without deleting its rows, a password mismatch, a direct or indirect privileged membership, an existing compatible role without memberships, a conflicting or compatible role already present on a volume, and password rotation followed by container recreation. Conflicting roles and existing rows are left in place.

## Architectural boundaries

The current code owns application construction, typed runtime settings, versioned route registration, one discovery endpoint, generated API documentation, and the synchronous database engine and session lifecycle.

Business tables, Alembic migrations, authentication, and marketplace behavior are outside this step.

### Local database limitations

This Compose file is not a production database configuration. The example passwords are public local values. The image trusts local sockets and TCP from `127.0.0.1`. `PUBLIC` still has the privileges shipped by PostgreSQL 18, including `CONNECT` on a new database and `USAGE` on `public`; the application role itself is not granted broad schema or table access. There is no TLS, no backup, no statement timeout, and no row-level security policy. `SecretStr` hides ordinary representations and does not encrypt credentials. One process owns one pool of five connections plus five overflow connections. A healthy `depends_on` condition does not keep the database available after startup.

## Related Project

This project builds upon domain knowledge developed in [Marketplace Operations Analytics](https://github.com/dahlp94/marketplace-operations-analytics).

Historical Olist data will be kept separate from application-generated transactional records. Synthetic marketplace data will be explicitly documented.
