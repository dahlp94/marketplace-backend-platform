# Marketplace Backend Platform

A production-oriented backend for a multi-seller e-commerce marketplace.

## Project Overview

Marketplace Backend Platform is designed to support transactional e-commerce operations, including customer and seller management, product catalogs, inventory reservation, shopping carts, order processing, simulated payments, and fulfillment.

The project emphasizes transactional correctness, concurrency control, API security, reliability, automated testing, and performance engineering.

## Development Status

Implemented the backend foundation using FastAPI with versioned API routing, typed runtime configuration, and synchronous PostgreSQL access through SQLAlchemy and psycopg. Docker Compose runs that process and a PostgreSQL 18 database for local development. The application opens a connection only when a request uses a database session. It does not connect while handling `GET /health` or `GET /api/v1/info`. `GET /ready` runs `SELECT 1` with the application login. Alembic is configured for the `marketplace` schema with an empty baseline revision. The bootstrap administrator creates that schema and the `marketplace_migrator` login when migration credentials are supplied. Startup does not run migrations. API startup does not require the migration role.

Customer persistence is implemented as a SQLAlchemy model and an Alembic
revision for `marketplace.customers`. Seller persistence is implemented as
a SQLAlchemy model and an Alembic revision for `marketplace.sellers`.
Product persistence is implemented as a SQLAlchemy model and an Alembic
revision for `marketplace.products`. The versioned API can create and
retrieve customers, sellers, and products. These endpoints are for trusted
development environments and use synthetic data until authentication and
authorization are implemented.

Implemented now:

- Importable ASGI application at `marketplace.main:app`
- Application factory `create_app()`; database resources are created in the ASGI lifespan and are not contacted during construction
- Typed settings in `marketplace.core.config`, including optional database settings
- Synchronous SQLAlchemy engine and session factory in `marketplace.core.database`
- Shared SQLAlchemy `DeclarativeBase` and metadata in `marketplace.db`
- Shared email normalization and HTTP validation in `marketplace.common.email`
- Customer ORM mapping in `marketplace.customers`, registered through `register_models()`
- Seller ORM mapping in `marketplace.sellers`, registered through `register_models()`
- Product ORM mapping in `marketplace.products`, registered through `register_models()`
- Alembic environment in the `marketplace.migrations` package, with an empty baseline revision, a customers table revision, a sellers table revision, and a products table revision
- Migration login `marketplace_migrator`, schema `marketplace` owned by that login, and one-off Alembic commands in the API image
- Migration settings that are separate from application settings and FastAPI startup
- Request-local session dependency in `marketplace.api.dependencies`
- Central API router mounted at `/api/v1`
- `POST /api/v1/customers` and `GET /api/v1/customers/{customer_id}`
- `POST /api/v1/sellers` and `GET /api/v1/sellers/{seller_id}`
- `POST /api/v1/products` and `GET /api/v1/products/{product_id}`
- `GET /api/v1/info`, which does not use the database
- `GET /health`, which reports process liveness and does not use the database
- `GET /ready`, which probes the application database with `SELECT 1`
- Generated OpenAPI schema, Swagger UI, and ReDoc in development and test
- Configuration, lifecycle, and API checks
- Ruff linting, mypy type checking, and GitHub Actions CI for the ordinary test suite
- Multi-stage API image
- Compose services for the API and PostgreSQL, with a named data volume and a separate `marketplace_app` login

Planned for later steps:

- The broader automated test suite
- Authentication and authorization
- Authentication, remaining catalog features, carts, orders, payments, and inventory
- Redis, Celery, RabbitMQ, and AWS

## Architecture

The application is a modular monolith. HTTP routing lives under `src/marketplace/api`. Runtime configuration and database infrastructure live in `src/marketplace/core`. Shared SQLAlchemy metadata lives in `src/marketplace/db`. Alembic lives in `src/marketplace/migrations`. Application construction lives in `src/marketplace/main.py`.

PostgreSQL is the system of record for marketplace data. This step connects with SQLAlchemy's synchronous psycopg dialect. The business tables are `marketplace.customers`, `marketplace.sellers`, and `marketplace.products`. The migration history starts at an empty baseline, creates the customers table, creates the sellers table, and then creates the products table. The Compose database service is local infrastructure only.

A request is handled as follows:

1. Uvicorn accepts the TCP connection and calls the FastAPI application through ASGI.
2. FastAPI matches the method and path.
3. `GET /health` returns a `HealthResponse` without using the database. `GET /ready` probes PostgreSQL and returns a `ReadinessResponse`, or an unavailable response when the probe fails. `GET /api/v1/info` returns an `ApiInfoResponse`. Customer, seller, and product routes use a request-scoped session: create commits after a successful insert, and retrieval does not commit. FastAPI serializes each response model to JSON.

`/api/v1` is applied once, where the versioned router is mounted. Endpoint functions on that router declare paths relative to that prefix. Future domain routers should be included on `api_router` in `src/marketplace/api/router.py`. Liveness and readiness are registered on `health_router` with no prefix.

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
- Alembic 1.20.1, a direct runtime dependency for database migrations
- email-validator 2.4.0, a direct runtime dependency for customer and seller email syntax checks
- Git
- Docker Engine with Docker Compose v2, for the local API and PostgreSQL containers
- PostgreSQL 18, as the local database service

### Development dependencies

- pytest 9.2.0
- httpx 0.29.0, used by FastAPI's `TestClient`
- Ruff 0.17.8, for linting `src` and `tests`
- mypy 2.5.0, for static type checking of `src/marketplace`

These support the current smoke checks. They are not the full test framework planned for a later step. Starlette 1.10, which FastAPI 0.168.1 installs, warns that `TestClient` should move from `httpx` to `httpx2`. The checks still pass on `httpx`. That replacement is left for the testing step so this change does not add a dependency.

### Planned

- Redis
- Celery
- RabbitMQ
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

## Database migrations

Alembic manages the `marketplace` schema. The application metadata lives on `Base` in `marketplace.db.base`. That class is a SQLAlchemy 2 `DeclarativeBase` with one `MetaData` object. Its default schema is `marketplace`. The customer, seller, and product models are registered on that metadata.

`register_models()` in that module is the registration point. It imports `marketplace.customers.models`, `marketplace.sellers.models`, and `marketplace.products.models`. Alembic calls `register_models()` before it reads `Base.metadata`. There is no package scan and no `metadata.create_all()`. Repeated calls are safe.

## Customer persistence

`marketplace.customers.Customer` maps to `marketplace.customers`. Callers own the SQLAlchemy session and commit successful writes. The request session dependency still does not commit.

| Column | Rules |
| --- | --- |
| `id` | UUID primary key, generated by PostgreSQL `gen_random_uuid()` |
| `first_name` | `VARCHAR(100)`, required, Unicode allowed, blank and ASCII-whitespace-only values rejected |
| `last_name` | `VARCHAR(100)`, required, Unicode allowed, blank and ASCII-whitespace-only values rejected |
| `email` | `VARCHAR(254)`, required, unique, stored as a canonical ASCII identifier |
| `created_at` | Timezone-aware timestamp, generated by PostgreSQL `now()` |

Email is a case-insensitive identifier for this prototype. Customer and seller persistence share that policy through `marketplace.common.email`. The ORM trims ASCII whitespace and lowercases the value before persistence. The documented ASCII whitespace characters are space, tab, line feed, vertical tab, form feed, and carriage return. PostgreSQL stores only the canonical form: trimmed, lowercase under the `C` collation, and ASCII-only. Direct SQL cannot insert mixed-case, padded, blank, or non-ASCII email values. HTTP creation applies the same canonical form, rejects non-ASCII input before lowercasing, and checks practical email syntax with `email-validator`. It does not perform DNS deliverability checks or mailbox-ownership checks. Customer email uniqueness is scoped to `marketplace.customers`. A customer and a seller may share the same canonical email.

Named check constraints enforce nonblank names and canonical email. The unique constraint `uq_customers_email` is the email index. `marketplace_migrator` owns the table. `marketplace_app` receives `SELECT` and `INSERT` only. It does not receive `UPDATE`, `DELETE`, or access to `marketplace.alembic_version`.

## Seller persistence

`marketplace.sellers.Seller` maps to `marketplace.sellers`. Callers own the SQLAlchemy session and commit successful writes. The request session dependency still does not commit. There is no foreign key between customers and sellers.

| Column | Rules |
| --- | --- |
| `id` | UUID primary key, generated by PostgreSQL `gen_random_uuid()` |
| `business_name` | `VARCHAR(150)`, required, Unicode allowed, blank and ASCII-whitespace-only values rejected |
| `email` | `VARCHAR(254)`, required, unique among sellers, stored as a canonical ASCII identifier |
| `created_at` | Timezone-aware timestamp, generated by PostgreSQL `now()` |

Seller email uses the shared policy in `marketplace.common.email`. Different sellers may share a business name. Seller email uniqueness is scoped to `marketplace.sellers`. Named check constraints are `ck_sellers_business_name_not_blank`, `ck_sellers_email_not_blank`, and `ck_sellers_email_canonical`. The unique constraint is `uq_sellers_email`. `marketplace_migrator` owns the table. `marketplace_app` receives `SELECT` and `INSERT` only.

## Product persistence

`marketplace.products.Product` maps to `marketplace.products`. Callers own the SQLAlchemy session and commit successful writes. The request session dependency still does not commit. Every product belongs to exactly one existing seller.

| Column | Rules |
| --- | --- |
| `id` | UUID primary key, generated by PostgreSQL `gen_random_uuid()` |
| `seller_id` | UUID, required, foreign key to `marketplace.sellers.id`, `ON DELETE RESTRICT` |
| `name` | `VARCHAR(200)`, required, Unicode allowed, blank and ASCII-whitespace-only values rejected |
| `price` | `NUMERIC(12, 2)`, required, Python `Decimal`, greater than zero and at most `9999999999.99` |
| `created_at` | Timezone-aware timestamp, generated by PostgreSQL `now()` |

Identical product names are allowed within one seller and across sellers. The foreign key `fk_products_seller_id_sellers` is the authority for seller existence. Deleting a seller that still owns products is rejected. The index `ix_products_seller_id` supports lookups by seller. Named check constraints are `ck_products_name_not_blank` and `ck_products_price_positive`. The price check is `price > 0 AND price <= 9999999999.99`, which also rejects PostgreSQL numeric `NaN` and non-finite values. `marketplace_migrator` owns the table. `marketplace_app` receives `SELECT` and `INSERT` only. Product creation does not require additional privileges on `marketplace.sellers`.

HTTP prices are USD amounts for this single-currency prototype. The request body must send `price` as a JSON string containing a plain positive decimal amount with ASCII digits, at most ten integer digits, and at most two fractional digits. JSON numbers, signs, whitespace, currency symbols, commas, scientific notation, `NaN`, and infinity are rejected. Excess fractional precision is rejected rather than rounded. Responses serialize `price` as a JSON string with exactly two fractional digits. PostgreSQL `NUMERIC(12,2)` can round excess fractional precision during direct database writes. HTTP validation rejects that precision before storage.

Constraint names are produced by the metadata naming convention:

| Object | Pattern |
| --- | --- |
| Primary key | `pk_<table>` |
| Foreign key | `fk_<table>_<columns>_<referenced_table>` |
| Unique constraint | `uq_<table>_<columns>` |
| Index | `ix_<table>_<columns>` |
| Check constraint | `ck_<table>_<constraint_name>` |

Multiple columns are joined with `_` in constraint order. A check constraint must be given an explicit name. SQLAlchemy uses that name in the pattern above. An unnamed check constraint is rejected.

Revision scripts live in `src/marketplace/migrations/versions/`. `[tool.alembic]` in `pyproject.toml` sets the script location to the installed package resource `marketplace:migrations`. There is no `alembic.ini`, and the tracked configuration does not contain a database URL.

The baseline revision is empty. It has no parent. It does not create the schema, a role, or tables. The bootstrap administrator creates schema `marketplace` and makes `marketplace_migrator` its owner before an online upgrade. Alembic then creates `marketplace.alembic_version` in that schema. The connected migration login owns that table. `marketplace_app` receives `USAGE` on the schema and does not receive access to the version table. Revision `b7e4c19a2d80` creates `marketplace.customers`, leaves ownership with `marketplace_migrator`, and grants `SELECT` and `INSERT` on that table to `marketplace_app`. Revision `c8a3f17e4b20` creates `marketplace.sellers` from that customers revision, leaves ownership with `marketplace_migrator`, and grants `SELECT` and `INSERT` on the sellers table to `marketplace_app`. Revision `c4990db767cd` creates `marketplace.products` from that sellers revision, leaves ownership with `marketplace_migrator`, and grants `SELECT` and `INSERT` on the products table to `marketplace_app`.

`[tool.alembic]` in `pyproject.toml` is the Alembic configuration. The runtime image copies that file to `/home/marketplace/pyproject.toml` and sets `ALEMBIC_CONFIG` to the same path. The file contains no database URL and no password. Alembic loads `script_location = marketplace:migrations` from it and reads `env.py`, `script.py.mako`, and the revision scripts from the installed package. A source checkout is not mounted into the image.

`alembic heads` is the newest revision in the files. `alembic history` lists those revisions. `alembic current` reads `marketplace.alembic_version` from a database. Head and current are the same only after an online `upgrade head` has been applied. Until then, current is not a file-history command.

These commands do not connect and do not need migration or application credentials:

```bash
uv run --locked alembic heads
uv run --locked alembic history
uv run --locked alembic upgrade head --sql
```

`upgrade head --sql` prints PostgreSQL SQL for moving from an empty database to head, including the schema-qualified version table. It does not apply that SQL. `alembic revision -m "..."` writes a new file from `script.py.mako` and also does not connect, unless `--autogenerate` is added.

These commands open a migration connection. They require the provisioned schema, the `marketplace_migrator` login, and a reachable database. Compose does not publish port 5432, so a process on the host cannot open that connection to the Compose database. Use the one-off container commands below for the Compose cluster. Use the host commands when `MARKETPLACE_DB_HOST` is a database the host can reach.

```bash
uv run --locked alembic upgrade head
uv run --locked alembic current
uv run --locked alembic check
uv run --locked alembic downgrade -1
uv run --locked alembic downgrade base
uv run --locked alembic revision --autogenerate -m "describe the change"
```

`alembic check` prints `No new upgrade operations detected.` when `Base.metadata` matches the `marketplace` schema. The version table is excluded from that comparison. Autogenerate compares `Base.metadata` with the database and writes a draft revision. Review that draft before using it. Reflection is limited to the `marketplace` schema. Other PostgreSQL schemas, including `public`, are excluded. Run autogenerate from a checkout or another writable directory. The installed package in the image is owned by root, so the image is not the place to write a new revision. FastAPI startup does not call Alembic.

Online autogenerate uses the migration engine. That engine passes `search_path=public` as a connection startup option, before SQLAlchemy reads `current_schema()` and Alembic replaces the current schema with `None` in the name filter. `marketplace` therefore stays an explicit schema in both reflection and metadata comparison, including when the migration role's stored search path lists `marketplace` first. The startup option applies only to that migration session. It does not change the role or the database, and the FastAPI engine does not set it. Offline SQL generation does not open a connection.

Run one Alembic process at a time. This project does not take an advisory lock, and it does not run migrations from more than one process. Two overlapping upgrades can both read the same version and try to apply the next revision.

PostgreSQL runs the migration in one transaction (`transactional_ddl` is enabled). A failure rolls that transaction back: objects created by the failed revision are removed, and `marketplace.alembic_version` stays on the last committed revision. Fix the revision and run `upgrade head` again. Do not edit the version table by hand. This project does not use autocommit migrations, concurrent index builds, or a custom transaction wrapper. A migration that disables transactional DDL would not have this rollback.

`downgrade -1` moves one step toward the base. From the products revision, that drops `marketplace.products` and returns to the sellers revision. From the sellers revision, that drops `marketplace.sellers` and returns to the customers revision. From the customers revision, that drops `marketplace.customers` and returns to the empty baseline. `downgrade base` runs every downgrade until no revision remains. The baseline downgrade is empty, so it does not drop the `marketplace` schema. Alembic removes the version row. A later upgrade stamps the version again. Destructive downgrades are not a backup. A downgrade that drops a table deletes the data in it. Take a database backup before a downgrade that can destroy data, and prefer expand-and-contract changes: add the new shape while the old one still works, move readers and writers, then remove the old shape in a later revision.

The supported Compose migration command is a one-off container. It uses the API image and the password file `.secrets/marketplace_migration_db_password`. `compose.alembic.yaml` mounts that file into the one-off container only. The container starts as root, copies the bytes to a mode `0400` file owned by uid 10001, and runs the command as that user. Compose does not read `.env.migration`, so a `$` in the password file stays the character the Python loader reads. Do not include `compose.alembic.yaml` with `up`. The entrypoint refuses `uvicorn`. Including that file with `up` would attach the migration secret to the API service.

```bash
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.alembic.yaml \
  run --rm api alembic upgrade head
```

The same prefix works for `heads`, `history`, `current`, `check`, `downgrade -1`, `downgrade base`, and `upgrade head --sql`. Offline commands do not need the extra Compose file or a database. The service environment sets `MARKETPLACE_DB_HOST=db`. Compose does not load `.env.migration`, so a host written there is used only by a process on the host.

Production runs the same image as a one-off job with the migration secret supplied only to that job. The API service does not receive it, and the process does not migrate during startup. Keep one runner. Review autogenerate output before it is applied. Expand and contract so a running application never depends on a column or table that the same deploy drops.

### Migration credentials

Online commands use `MigrationSettings` in `marketplace.core.migration_config`. That model is not loaded by `Settings` or by application startup. FastAPI can start when the migration password is missing or invalid.

| Variable | Required online | Default |
| --- | --- | --- |
| `MARKETPLACE_DB_HOST` | Yes | none |
| `MARKETPLACE_DB_PORT` | No | `5432` |
| `MARKETPLACE_DB_NAME` | Yes | none |
| `MARKETPLACE_MIGRATION_DB_USER` | Yes | none |
| `MARKETPLACE_MIGRATION_DB_PASSWORD` | One of the two password sources | none |
| `MARKETPLACE_MIGRATION_DB_PASSWORD_FILE` | One of the two password sources | none |

The intended migration username is `marketplace_migrator`. `MARKETPLACE_DB_USER` and `MARKETPLACE_DB_PASSWORD` are application credentials. Host, port, and database name are the application database location. The migration username and password are separate.

Set exactly one password source. If a direct password and a password file are both visible after source precedence is applied, loading fails. A value in a lower-precedence source still counts. To switch sources, remove the other one from the constructor, the environment, and `.env.migration`.

Within one channel, the first source in this list wins:

1. Arguments passed to `MigrationSettings(...)` or `MigrationSettings.model_validate()`.
2. Operating-system environment variables.
3. `.env.migration`, read once with `${...}` expansion disabled.
4. `MARKETPLACE_DB_HOST`, `MARKETPLACE_DB_PORT`, and `MARKETPLACE_DB_NAME` in `.env`. The application username and password in that file are ignored.
5. Port `5432` when the port is omitted.

`_env_file=None` skips both dotenv files. `model_validate()` calls the same constructor, including when the mapping is empty, so that call reads the environment and the dotenv files. A mapping may include `_env_file`. A missing `.env.migration` does not by itself fail when the environment already has the required values. Empty, whitespace-only, and NUL values are rejected. Unknown non-empty keys in `.env.migration` are rejected without printing the value. Application `.env` parsing is unchanged, and `MARKETPLACE_MIGRATION_*` keys in that file are still rejected.

The password may contain spaces, URL-reserved characters, quotes, backslashes, percent signs, dollar signs, and `${...}` text. Those characters stay literal for an environment variable, for an unquoted, single-quoted, or double-quoted `.env.migration` value, and for a password file. A defined or undefined `${...}` name is not substituted. `.env.migration` is not parsed a second time by the default dotenv loader.

Create the local migration file from the example. Do not commit the copy:

```bash
cp .env.migration.example .env.migration
```

`.env.migration` is gitignored. `.env.migration.example` is tracked and contains no real password. The example leaves the direct password set and shows the file path as a comment, so copying it does not select both sources.

Create the file Compose mounts. That directory is gitignored and excluded from the image build. A quoted heredoc keeps `$`, quotes, and `${...}` literal, and it writes one trailing newline:

```bash
mkdir -p .secrets
umask 077
cat > .secrets/marketplace_migration_db_password <<'EOF'
replace-with-a-local-migration-password
EOF
```

For a host Alembic command that uses this same file, comment `MARKETPLACE_MIGRATION_DB_PASSWORD` in `.env.migration` and uncomment `MARKETPLACE_MIGRATION_DB_PASSWORD_FILE`. Leave the direct password unset. Compose does not read `.env.migration`. It mounts the file above.

A password file is one UTF-8 line. The loader reads the bytes and decodes them as strict UTF-8. It does not expand variables, shell quotes, or Compose substitutions. A final LF or CRLF is removed. A final CR by itself is rejected. Any other line break, including a second newline or a Unicode line separator, is rejected. NUL is rejected. An empty or whitespace-only result is rejected. Spaces and tabs around a real password are kept. `strip()` is not applied to an accepted password. A missing path, a directory, an unreadable file, and invalid UTF-8 fail without including the file contents in the error. The local path used by the example is `.secrets/marketplace_migration_db_password`. That directory is gitignored and excluded from the Docker build context. Do not commit a real file there.

Compose and the provisioning script read those same file bytes. `compose.migration.yaml` and `compose.alembic.yaml` mount `.secrets/marketplace_migration_db_password` and set `MARKETPLACE_MIGRATION_DB_PASSWORD_FILE` to `/run/marketplace/migration_db_password` inside the container. The direct password is not set on those paths. This Compose release mounts a file secret as root with mode `0600` and ignores secret `uid`, `gid`, and `mode`. The database entrypoint copies the bytes to a mode `0400` file owned by `postgres` before PostgreSQL switches users. The Alembic entrypoint copies them to a mode `0400` file owned by uid 10001 and then switches to that user. The long-running API service does not receive the variable or either path.

A direct `MARKETPLACE_MIGRATION_DB_PASSWORD` still works for a host process, and for a container that receives that variable and not the file variable. Do not set both. `.env.migration` remains the host dotenv file. Compose does not load it. A `$` in that file is literal for the Python loader.

The loader wraps a `str`, UTF-8 `bytes`, or `SecretStr` password as `SecretStr` before pydantic-settings records source values. A constructor key that matches `migration_db_password` in any letter case is that field and is sealed the same way. A constructor key that matches `MARKETPLACE_MIGRATION_DB_PASSWORD` in any letter case is rejected, and supplying more than one of these password keys is rejected. Those rejected values are left out of the error and out of settings source debug logs. The operating-system variable of that name remains the environment password source. Other password types are rejected. With `PYDANTIC_SETTINGS_DEBUG` enabled and `pydantic_settings` logging at `DEBUG`, the source diagnostic shows `SecretStr('**********')` for the migration password. That switch is unchanged for application settings, and migration loading does not disable logging or change process-wide debug flags.

`str`, `repr`, and `model_dump_json()` on a loaded `MigrationSettings` hide the password. `get_secret_value()` still returns it. `hide_input_in_errors=True` still hides inputs in the printed error. It is not the structured-error control. `MigrationSettings()` and `model_validate()` replace a validation error with one that keeps field locations, error types, and messages. Password inputs are omitted. A missing-field input is the whole submitted mapping, so that input is omitted too. Scalar inputs for other fields, such as an invalid port, remain. `__cause__` and `__context__` on the replacement are unset. `model_validate()` uses this constructor, so it reads the same environment variables and dotenv files, and mapping keys win over those sources.

The migration URL is built with `URL.create()`. The migration engine uses `NullPool`, `echo=False`, `hide_parameters=True`, the same `connect_timeout` as the application engine, and a session `search_path` of `public`. It does not log the password. It is not the FastAPI pool, and it is disposed when the command finishes, including when the command fails. Offline SQL generation uses a credential-free URL and does not load migration settings.

`.dockerignore` excludes `.env.*`, which includes `.env.migration`, and `.secrets`, so neither the dotenv password nor the password file is part of the image build context. Compose mounts the password file when a migration command asks for it. The image build does not copy it.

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

`docker compose --env-file .env.compose up --build api` also starts `db`. The API waits until the database service is healthy. The healthcheck command is `pg_isready` and then the read-only role validator. `pg_isready` only reports that the server accepts connections. The validator exits successfully only when `marketplace_app` matches the application login. It does not authenticate, and it does not prove that `APP_DB_PASSWORD` matches the stored password. Compose will not start the API while that command fails, including when an existing volume has a missing or conflicting application role. The API process still does not connect during startup. `GET /health` and `GET /api/v1/info` do not use the database, so either response can succeed while PostgreSQL is down. `GET /ready` runs `SELECT 1` with the application login and returns 503 when that probe fails. A healthy dependency does not mean PostgreSQL will remain available.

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

The bootstrap superuser comes from `POSTGRES_USER`. The API uses the separate login `marketplace_app`. Alembic uses `marketplace_migrator`. On a new data directory, `docker/postgres/init/01-create-app-role.sh` runs from `/docker-entrypoint-initdb.d`. The file is mounted read-only and must stay executable so the image runs it with Bash. Both logins are `LOGIN`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, and `NOBYPASSRLS`. Neither owns the database, and neither has a membership in another role. The script grants `CONNECT` on the application database to the application login. It does not create business tables.

The migration login and schema `marketplace` are created when the database container can read the migration password file and `MARKETPLACE_MIGRATION_DB_USER` is `marketplace_migrator`. A container that is given only `MARKETPLACE_MIGRATION_DB_PASSWORD`, with the file variable unset, still provisions from that variable. The Compose overlay uses the file. The schema owner is `marketplace_migrator`. The script grants that login `CONNECT` and grants `marketplace_app` `USAGE` on the schema. It does not grant `CREATE` on the schema to the application login, it does not grant access to `marketplace.alembic_version`, and it does not install default privileges. `PUBLIC` keeps the PostgreSQL 18 database defaults, including `CONNECT` and `TEMPORARY`. The script does not revoke those. It fails if `PUBLIC` or either login has `CREATE` on schema `public`, or if `PUBLIC` or either login has `CREATE` on the database. The database check for `PUBLIC` applies even when those logins do not exist yet.

Before any role creation or grant, the script reads role attributes, memberships, database privileges, schema ownership, and default privileges. Global default privileges are rows in `pg_default_acl` whose namespace is 0. Schema-specific rows name a schema. PostgreSQL adds the schema-specific grants to the global grants for the role that creates the object; a schema grant does not cancel a global grant. For objects `marketplace_migrator` will create, a table privilege (including `MAINTAIN`) or a sequence privilege is rejected when the grantee is `marketplace_app`, `PUBLIC`, or a role whose privileges `marketplace_app` can use. Defaults for another creator, another schema, or an unrelated grantee stay in place. This check runs before `marketplace.alembic_version` exists. The script does not revoke or rewrite default privileges.

A rejected preflight exits without creating roles, grants, or the schema. Passwords and existing rows stay as they were. When the checks pass, `CONNECT`, creation of schema `marketplace`, and `USAGE` commit as one transaction. Creating a login is a separate commit: password authentication opens a second connection, and that connection cannot see an uncommitted role. If a role commit succeeds and a later step fails, the role remains and its password is unchanged. The next run reuses it. Authentication and role creation are not one atomic transaction. Nothing is revoked, and incompatible ownership is not repaired.

`compose.yaml` does not pass the migration password or mount the password file. Fresh provisioning uses a second Compose file that mounts `.secrets/marketplace_migration_db_password` into the database service only. Create that file before this command:

```bash
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.migration.yaml \
  up --build
```

Without `compose.migration.yaml`, the database still starts, `marketplace_app` is still created, and the API can still start. The migration role is absent until you supply the password and run the script. API startup does not require the migration role. The healthcheck still checks only `marketplace_app`.

The official image runs scripts in `/docker-entrypoint-initdb.d` only when the data directory is empty. An existing volume does not run `01-create-app-role.sh` again. Recreate the database container with the migration file, without deleting the volume, so the container copies the current password file, then run the script:

```bash
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.migration.yaml \
  up -d --force-recreate
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.migration.yaml \
  exec -T db /docker-entrypoint-initdb.d/01-create-app-role.sh
```

Do not add `-v`. Rows already in the volume stay in place. If the migration role or schema is incompatible, the script exits without changing that role, its password, its memberships, or schema ownership.

The database healthcheck is one shell command: `pg_isready` against `127.0.0.1:5432`, then `/usr/local/bin/validate-app-role.sh --require`. Compose reports `service_healthy` only when that command exits 0. The API service uses `depends_on` with `condition: service_healthy`, so it does not start while the command fails. `pg_isready` does not authenticate and does not inspect roles. The validator is the same read-only check the provisioning script uses for `marketplace_app`. It exits 0 only when `marketplace_app` can log in, is not a superuser, cannot create databases or roles, is not a replication role, cannot bypass row-level security, does not own the application database, and has no explicit membership in another role. A membership is rejected even when the privileged role is reached only through an intermediate role. The validator does not revoke memberships, change passwords, rotate credentials, or delete data. It does not check `APP_DB_PASSWORD`. It does not check `marketplace_migrator`. API startup does not require the migration role.

On a new volume, the initialization script creates a compatible role before the server is left running, so the healthcheck can pass and the API can start.

On an existing volume where `marketplace_app` has not been provisioned, the server can accept connections while the role check still fails. The database service does not become healthy, and Compose does not start the API. `docker compose exec` does not wait for `service_healthy`, so provision the role while the database container is running and the service is not yet healthy:

```bash
docker compose --env-file .env.compose exec -T db \
  /docker-entrypoint-initdb.d/01-create-app-role.sh
```

The database container already has `APP_DB_PASSWORD`. If the role is absent, the script creates it and grants `CONNECT`. If the role already has the required attributes and no memberships, the script leaves the stored password unchanged and checks `APP_DB_PASSWORD` with a TCP login to a non-loopback address. Local sockets and `127.0.0.1` are `trust` in the image's `pg_hba.conf`, so they are not used as proof of the password. If that login fails, the script prints a fixed authentication message and does not forward client stderr. If the role conflicts, the script exits without changing the role, its password, its memberships, or database ownership. Neither failure asks for the volume to be removed. Existing rows stay in place. After a successful provision, the next healthcheck can pass. Start the API with `docker compose --env-file .env.compose up -d`, or leave an earlier `up` running so it proceeds when the service becomes healthy.

The script rejects an empty credential and rejects `POSTGRES_USER=marketplace_app` or `POSTGRES_USER=marketplace_migrator`. It does not echo the password or pass it as a process argument. To create a missing role, it writes the password to a mode `0600` temporary file and removes that file when the script exits, including when creation fails. Base64 is a transfer encoding so the value can contain characters that a raw text copy would mishandle. Base64 does not protect the secret. `psql` loads the file with client-side `\copy` and quotes the value with `format(%L)`. Creation errors that might quote the statement are discarded. `psql` runs with `-w` and `ON_ERROR_STOP=1`.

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

### Changing the migration password

The migration password is a separate stored secret. Editing `.env.migration` or the password file does not change it. The provisioning script does not change it either. Reset it in the same interactive session, with a prompt:

```
\password marketplace_migrator
```

Then write that same literal value to `.secrets/marketplace_migration_db_password`. For a host process, point `.env.migration` at that file and leave the direct password unset, or put the password in the direct variable and leave the file variable unset. Do not set both. Recreate the database container with `compose.migration.yaml` and without `-v` when a later provisioning run must copy the new file. The copy is made when that container starts. The next `docker compose run` copies the file into the one-off Alembic container, so that command does not need the API container to be recreated. Do not add the migration password to `.env.compose` or to the API service. Shell tracing would print a password held in a variable; do not enable it.

### Engine, pool, and sessions

`create_app()` stores settings and registers a lifespan. It does not open a socket or a database connection. When the lifespan starts, a configured application builds one SQLAlchemy engine and one `sessionmaker` on a worker thread. An unconfigured application records that no database is enabled. Startup does not run `SELECT 1` and does not retry. `GET /ready` runs that statement on the application session when the route is called. Shutdown calls `Engine.dispose()` and clears the application reference. The next lifespan builds a new engine. Two application instances do not share an engine.

The engine uses the `postgresql+psycopg` URL built by `URL.create()`. The password is not concatenated into a connection string. The initial pool is SQLAlchemy's `QueuePool`: `pool_size=5`, `max_overflow=5`, `pool_timeout=10`, `pool_pre_ping=True`, and `connect_args={"connect_timeout": 5}`. `echo` is false and `hide_parameters` is true. Recycling and isolation stay at the driver and server defaults. Those pool values are not environment variables. psycopg's own pool is not used.

`pool_pre_ping` checks a pooled connection before it is reused, which recovers a connection whose backend was terminated. It does not make a stopped database available. A request that needs a session fails until PostgreSQL accepts a new connection. `GET /health` and `GET /api/v1/info` do not take a session, so they can succeed while the database is down. `GET /ready` takes one application session and runs `SELECT 1`.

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
| `GET` | `/health` | `200` JSON liveness status. Does not use the database. |
| `GET` | `/ready` | `200` JSON when the database probe succeeds. `503` JSON when it does not. |
| `GET` | `/api/v1/info` | `200` JSON service description |
| `POST` | `/api/v1/customers` | `201` JSON customer. `409` when the email already exists. |
| `GET` | `/api/v1/customers/{customer_id}` | `200` JSON customer. `404` when the identifier is unknown. |
| `POST` | `/api/v1/sellers` | `201` JSON seller. `409` when the email already exists. |
| `GET` | `/api/v1/sellers/{seller_id}` | `200` JSON seller. `404` when the identifier is unknown. |
| `POST` | `/api/v1/products` | `201` JSON product. `404` when the seller does not exist. |
| `GET` | `/api/v1/products/{product_id}` | `200` JSON product. `404` when the identifier is unknown. |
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

### Liveness

`GET /health` reports that the process can answer HTTP. It does not acquire a database connection, and it does not depend on database settings. Orchestrators can call it while PostgreSQL is stopped. The route is mounted at the application root, outside `/api/v1`.

```bash
curl -i http://127.0.0.1:8000/health
```

```http
HTTP/1.1 200 OK
content-type: application/json

{"status":"ok"}
```

### Readiness

`GET /ready` reports whether this process can use its application database. It borrows one synchronous session from the existing application session dependency and runs `SELECT 1`. The session is closed before the response is sent, and the probe does not commit. The route uses the application login from `MARKETPLACE_DB_USER` and `MARKETPLACE_DB_PASSWORD`. It does not use the migration login or migration password.

A successful probe returns 200. The response is 503 when database settings are incomplete, the application lifespan has no session factory, the pool cannot check out a connection, or the statement fails. The body is the same in each of those cases. It does not include the exception message, a connection string, or credentials. OpenAPI documents the 503 response as `UnavailableResponse`.

```bash
curl -i http://127.0.0.1:8000/ready
```

Success:

```http
HTTP/1.1 200 OK
content-type: application/json

{"status":"ready"}
```

Database unavailable:

```http
HTTP/1.1 503 Service Unavailable
content-type: application/json

{"status":"unavailable"}
```

These responses use the same compact JSON encoding as `GET /api/v1/info`.

### Customers

`POST /api/v1/customers` and `GET /api/v1/customers/{customer_id}` are for trusted development environments. Use synthetic data only. Authentication and authorization are not implemented, so these routes must not be exposed as a public customer API.

Apply the customers migration before calling them. The application login needs the existing `SELECT` and `INSERT` grants on `marketplace.customers`. Startup does not run migrations.

```bash
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.alembic.yaml \
  run --rm api alembic upgrade head
```

Create a customer:

```bash
curl -i http://127.0.0.1:8000/api/v1/customers \
  -H "Content-Type: application/json" \
  -d '{"first_name":"Ada","last_name":"Lovelace","email":"  Ada.Lovelace@Example.COM  "}'
```

```http
HTTP/1.1 201 Created
content-type: application/json

{"id":"3fa85f64-5717-4562-b3fc-2c963f66afa6","first_name":"Ada","last_name":"Lovelace","email":"ada.lovelace@example.com","created_at":"2026-12-20T18:15:30.123456Z"}
```

The identifier and timestamp are generated by PostgreSQL. Clients cannot supply `id` or `created_at`. Names are trimmed, Unicode names are kept, and blank names are rejected. Email input must be ASCII. The stored value is trimmed and lowercased, then checked for practical syntax. The API does not look up MX records.

Retrieve that customer:

```bash
curl -i http://127.0.0.1:8000/api/v1/customers/3fa85f64-5717-4562-b3fc-2c963f66afa6
```

A duplicate email, including a differently capitalized or padded form of an existing address, returns:

```http
HTTP/1.1 409 Conflict
content-type: application/json

{"detail":"A customer with this email already exists."}
```

An unknown identifier returns `404` and `{"detail":"Customer not found."}`. A malformed identifier returns `422`. Invalid payloads also return `422`. If the application database is unavailable, the customer routes return `503`.

### Sellers

`POST /api/v1/sellers` and `GET /api/v1/sellers/{seller_id}` are for trusted development environments. Use synthetic data only. Authentication and authorization are not implemented, so these routes must not be exposed as a public seller API.

Apply the sellers migration before calling them. The application login needs the existing `SELECT` and `INSERT` grants on `marketplace.sellers`. Startup does not run migrations.

```bash
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.alembic.yaml \
  run --rm api alembic upgrade head
```

Create a seller:

```bash
curl -i http://127.0.0.1:8000/api/v1/sellers \
  -H "Content-Type: application/json" \
  -d '{"business_name":"  Café Müller  ","email":"  Sales@Northwind.Example  "}'
```

```http
HTTP/1.1 201 Created
content-type: application/json

{"id":"3fa85f64-5717-4562-b3fc-2c963f66afa6","business_name":"Café Müller","email":"sales@northwind.example","created_at":"2026-12-21T14:15:30.123456Z"}
```

The identifier and timestamp are generated by PostgreSQL. Clients cannot supply `id` or `created_at`. Unknown request fields are rejected. The business name is trimmed, Unicode names are kept, blank and whitespace-only names are rejected, embedded null characters are rejected, and the trimmed name may be at most 150 characters. Different sellers may share a business name. Email input must be ASCII. The stored value is trimmed and lowercased, then checked for practical syntax. The API does not look up MX records. Seller email uniqueness is scoped to `marketplace.sellers`. A seller may use the same canonical email as a customer.

Retrieve that seller:

```bash
curl -i http://127.0.0.1:8000/api/v1/sellers/3fa85f64-5717-4562-b3fc-2c963f66afa6
```

A duplicate seller email, including a differently capitalized or padded form of an existing seller address, returns:

```http
HTTP/1.1 409 Conflict
content-type: application/json

{"detail":"A seller with this email already exists."}
```

An unknown identifier returns `404` and `{"detail":"Seller not found."}`. A malformed identifier returns `422`. Invalid payloads also return `422`. If the application database is unavailable, the seller routes return `503` and `{"detail":"The application database is unavailable."}`.

### Products

`POST /api/v1/products` and `GET /api/v1/products/{product_id}` are for trusted development environments. Use synthetic data only. Authentication and authorization are not implemented, so these routes must not be exposed as a public catalog API.

Apply the products migration before calling them. The application login needs `SELECT` and `INSERT` on `marketplace.products` and the existing `SELECT` and `INSERT` grants on `marketplace.sellers`. Startup does not run migrations. Create the seller first, then create products with that seller identifier.

```bash
docker compose --env-file .env.compose \
  -f compose.yaml -f compose.alembic.yaml \
  run --rm api alembic upgrade head
```

Create a product:

```bash
curl -i http://127.0.0.1:8000/api/v1/products \
  -H "Content-Type: application/json" \
  -d '{"seller_id":"3fa85f64-5717-4562-b3fc-2c963f66afa6","name":"  Taza de café  ","price":"19.9"}'
```

```http
HTTP/1.1 201 Created
content-type: application/json

{"id":"7c9e6679-7425-40de-944b-e07fc1f90ae7","seller_id":"3fa85f64-5717-4562-b3fc-2c963f66afa6","name":"Taza de café","price":"19.90","created_at":"2026-12-24T15:15:30.123456Z"}
```

The identifier and timestamp are generated by PostgreSQL. Clients cannot supply `id` or `created_at`. Unknown request fields are rejected, including `inventory`, `currency`, and ownership metadata other than `seller_id`. The name is trimmed, Unicode names are kept, blank and whitespace-only names are rejected, embedded null characters are rejected, and the trimmed name may be at most 200 characters. Identical product names are allowed. `price` must be a JSON string such as `"19"`, `"19.9"`, `"19.99"`, `"0.01"`, or `"9999999999.99"`. The stored amount is USD. The response always uses two fractional digits, so `"19"` becomes `"19.00"` and `"19.9"` becomes `"19.90"`.

Retrieve that product:

```bash
curl -i http://127.0.0.1:8000/api/v1/products/7c9e6679-7425-40de-944b-e07fc1f90ae7
```

A missing seller returns:

```http
HTTP/1.1 404 Not Found
content-type: application/json

{"detail":"Seller not found."}
```

An unknown product identifier returns `404` and `{"detail":"Product not found."}`. A malformed identifier returns `422`. Invalid payloads, including a JSON numeric price or a price with more than two fractional digits, also return `422`. If the application database is unavailable, the product routes return `503` and `{"detail":"The application database is unavailable."}`.

### Documentation

In `development` and `test`, while the server is running:

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- OpenAPI document: http://127.0.0.1:8000/openapi.json

In `production` those paths, including `/docs/oauth2-redirect`, respond with HTTP 404. Hiding the documentation routes is not authentication or authorization. It only removes the generated documentation endpoints.

FastAPI generates the document from the route declarations when documentation is enabled. There is no separate handwritten API specification.

The application release version in that document comes from the installed project metadata (`0.1.0` in the current `pyproject.toml`). `api_version` in `GET /api/v1/info` stays `v1`. Those are different versions: one identifies this build, and the other identifies the HTTP contract.

## Quality checks

Ruff lints `src` and `tests`. mypy type-checks `src/marketplace`. The ordinary pytest suite does not need Docker, PostgreSQL, or application credentials.

```bash
uv sync --locked
uv run --locked ruff check src tests
uv run --locked mypy src/marketplace
uv run --locked python -m pytest -q
```

GitHub Actions runs those commands on pushes to `main`, on pull requests targeting `main`, and on manual `workflow_dispatch`. The workflow leaves `MARKETPLACE_RUN_DB_INTEGRATION` unset, so PostgreSQL integration tests stay skipped. Those integration tests remain opt-in and are not part of ordinary CI.

## Tests

```bash
uv lock --check
uv sync --locked
uv pip check
uv run --locked python -m pytest -q
```

The default pytest command does not need Docker or PostgreSQL. Integration tests are skipped unless `MARKETPLACE_RUN_DB_INTEGRATION=1`. Configuration behavior is covered in `tests/core/test_config.py` and `tests/core/test_database_config.py`. Engine and session construction are covered in `tests/core/test_database.py`. Migration settings, password files, metadata naming, customer mapping, seller mapping, product mapping, shared email policy, and the Alembic environment are covered in `tests/core/test_migration_config.py`, `tests/db/test_metadata.py`, `tests/customers/test_models.py`, `tests/sellers/test_seller_models.py`, `tests/products/test_product_models.py`, `tests/common/test_email.py`, and `tests/migrations/test_alembic.py`. Those checks do not need a running database. Lifespan and dependency behavior are covered in `tests/test_database_lifecycle.py`. Application construction is covered in `tests/test_app.py`. The versioned API contract is covered in `tests/api/test_info.py`. Customer HTTP contracts are covered in `tests/api/test_customer_api.py` and `tests/customers/test_schemas.py`. Seller HTTP contracts are covered in `tests/api/test_seller_api.py` and `tests/sellers/test_seller_schemas.py`. Product HTTP contracts are covered in `tests/api/test_product_api.py` and `tests/products/test_product_schemas.py`. Liveness and readiness are covered in `tests/api/test_health.py` and do not need a running database. The opt-in PostgreSQL checks include a readiness probe against a disposable database.

The opt-in PostgreSQL checks use disposable Compose projects and containers named with the prefix `marketplace-dbtest-`. They do not remove other projects, containers, or volumes. Build the local image first, from the repository root:

```bash
docker build -t marketplace-backend-platform:local .
MARKETPLACE_RUN_DB_INTEGRATION=1 uv run --locked python -m pytest -q tests/integration
```

Those checks connect over a Docker network, not through a published host port and not only through the database container's local socket. They cover authentication, role attributes, explicit commit and rollback, rollback when a session closes, pool reuse and checkout timeout, stale-connection recovery, a fresh initialization, provisioning an existing cluster without deleting its rows, a password mismatch, a direct or indirect privileged membership, an existing compatible role without memberships, a conflicting or compatible role already present on a volume, password rotation followed by container recreation, and `GET /health` together with `GET /ready` while PostgreSQL starts, stops, and accepts connections again. Migration checks cover both logins, schema ownership, effective privileges, upgrade and downgrade, and transactional rollback. Customer integration checks cover application inserts, canonical email storage, constraint enforcement, privilege boundaries, schema consistency after upgrade, downgrade, and re-upgrade, and HTTP creation and retrieval against a disposable database with the application login. Seller integration checks cover the sellers table, application `SELECT` and `INSERT` privileges, canonical email storage, seller email uniqueness, shared business names, a customer and seller sharing a canonical email, HTTP creation and retrieval, duplicate seller email returning `409`, and a downgrade from the sellers revision that preserves existing customer rows. Product integration checks cover the products table, application `SELECT` and `INSERT` privileges, the seller foreign key and deletion restriction, the seller identifier index, exact monetary persistence, rejection of zero, negative, and `NaN` prices, HTTP creation after seller creation, retrieval, missing-seller `404`, excess price precision `422`, and a downgrade from the products revision that preserves existing customer and seller rows. They also compare temporary metadata with a disposable database under the ordinary search path and under a migration-role search path of `marketplace, public`, and they reject unsafe global and schema-scoped default privileges before the version table exists. A rejected provisioning run is compared with the catalog state from before the run. Conflicting roles and existing rows are left in place.

## Architectural boundaries

The current code owns application construction, typed runtime settings, versioned route registration, one discovery endpoint, liveness and readiness endpoints, customer, seller, and product creation and retrieval endpoints, generated API documentation, the synchronous database engine and session lifecycle, shared SQLAlchemy metadata, shared email policy, customer persistence, seller persistence, product persistence, the Alembic environment, and provisioning of the migration login and `marketplace` schema.

Authentication and the remaining marketplace workflows are outside this step. Customer, seller, and product HTTP endpoints currently assume a trusted development environment.

### Local database limitations

This Compose file is not a production database configuration. The example passwords are public local values. The image trusts local sockets and TCP from `127.0.0.1`. `PUBLIC` still has the privileges shipped by PostgreSQL 18, including `CONNECT` on a new database and `USAGE` on `public`; the application role itself is not granted broad schema or table access. There is no TLS, no backup, no statement timeout, and no row-level security policy. `SecretStr` hides ordinary representations and does not encrypt credentials. One process owns one pool of five connections plus five overflow connections. A healthy `depends_on` condition does not keep the database available after startup.

## Related Project

This project builds upon domain knowledge developed in [Marketplace Operations Analytics](https://github.com/dahlp94/marketplace-operations-analytics).

Historical Olist data will be kept separate from application-generated transactional records. Synthetic marketplace data will be explicitly documented.
