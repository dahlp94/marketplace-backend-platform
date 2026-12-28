"""Opt-in migration provisioning checks.

Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run them. Disposable resources use
the marketplace-dbtest- prefix and are removed afterward. These tests do
not use an existing developer volume or .env.migration.
"""

import os
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

import psycopg
import pytest
from alembic.autogenerate import produce_migrations
from alembic.operations import ops
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Column, Integer, MetaData, Table, Text, text

from marketplace.core.migration_config import MigrationSettings, create_migration_engine
from marketplace.db.base import MARKETPLACE_SCHEMA, NAMING_CONVENTION
from marketplace.migrations.runtime import migration_context_options

pytestmark = pytest.mark.skipif(
    os.environ.get("MARKETPLACE_RUN_DB_INTEGRATION") != "1",
    reason=(
        "Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run disposable PostgreSQL "
        "integration tests."
    ),
)

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "docker" / "postgres" / "init" / "01-create-app-role.sh"
PASSWORD_LIB = REPO / "docker" / "postgres" / "migration-password-file.sh"
APP_VALIDATOR = REPO / "docker" / "postgres" / "validate-app-role.sh"
MIGRATION_VALIDATOR = REPO / "docker" / "postgres" / "validate-migration-role.sh"
BOUNDARY_VALIDATOR = REPO / "docker" / "postgres" / "validate-migration-boundary.sh"
VERSIONS = REPO / "src" / "marketplace" / "migrations" / "versions"
IMAGE = "marketplace-backend-platform:local"
POSTGRES_IMAGE = "postgres:18.7-trixie"
BASELINE = "f79ba87e0579"
CUSTOMERS = "b7e4c19a2d80"
SELLERS = "c8a3f17e4b20"
HEAD = "c4990db767cd"
MIGRATION_PASSWORD = "m!grate$/word'"
_OWNED: list[tuple[str, str]] = []

_FAILING_REVISION = '''"""intentional failure outside production history

Revision ID: c0ffee00dead
Revises: c4990db767cd
Create Date: 2026-12-17 00:00:00.000000

"""
from alembic import op


revision = "c0ffee00dead"
down_revision = "c4990db767cd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE marketplace.rollback_probe (id integer)")
    raise RuntimeError("intentional migration failure")


def downgrade() -> None:
    pass
'''


def _owned(kind: str, name: str) -> str:
    checked = name.split("|", 1)[-1] if kind == "compose" else name
    if not checked.startswith("marketplace-dbtest-"):
        raise RuntimeError(f"refusing to track an unrelated Docker name: {name}")
    _OWNED.append((kind, name))
    return name


def _token(prefix: str) -> str:
    return _owned(prefix, f"marketplace-dbtest-{prefix}-{uuid.uuid4().hex[:10]}")


def _redact(text: str, secrets_to_hide: list[str]) -> str:
    redacted = text
    for secret in secrets_to_hide:
        if secret:
            redacted = redacted.replace(secret, "[redacted]")
    return redacted


def _output(
    args: list[str],
    *,
    secrets_to_hide: list[str],
    disposable_credentials: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: int = 180,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    del secrets_to_hide
    if env is None:
        env = os.environ.copy()
        if disposable_credentials is not None:
            env.update(disposable_credentials)
    return subprocess.run(
        args,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
        cwd=cwd,
        env=env,
        check=False,
    )


def _run(
    args: list[str],
    *,
    secrets_to_hide: list[str],
    disposable_credentials: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: int = 180,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    result = _output(
        args,
        secrets_to_hide=secrets_to_hide,
        disposable_credentials=disposable_credentials,
        input_text=input_text,
        timeout=timeout,
        cwd=cwd,
        env=env,
    )
    if result.returncode != 0:
        details = _redact(f"{result.stdout}\n{result.stderr}", secrets_to_hide)
        raise AssertionError(details[-4000:])
    return result


@pytest.fixture(autouse=True)
def _remove_owned_resources():
    yield
    for kind, name in reversed(_OWNED):
        if kind == "container":
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
        elif kind == "volume":
            subprocess.run(["docker", "volume", "rm", "-f", name], capture_output=True, check=False)
        elif kind == "network":
            subprocess.run(["docker", "network", "rm", name], capture_output=True, check=False)
        elif kind == "compose":
            env_file, project = name.split("|", 1)
            cleanup_env = env_file
            temporary = None
            if not Path(env_file).is_file():
                temporary = Path(tempfile.mkstemp(prefix="marketplace-dbtest-")[1])
                temporary.write_text(
                    "POSTGRES_DB=marketplace\nPOSTGRES_USER=marketplace_admin\n"
                    "POSTGRES_PASSWORD=cleanup-only\nAPP_DB_PASSWORD=cleanup-only\n",
                    encoding="utf-8",
                )
                cleanup_env = str(temporary)
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    project,
                    "--env-file",
                    cleanup_env,
                    "-f",
                    str(REPO / "compose.yaml"),
                    "down",
                    "-v",
                    "--remove-orphans",
                ],
                cwd=REPO,
                capture_output=True,
                check=False,
            )
            Path(env_file).unlink(missing_ok=True)
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    _OWNED.clear()


@pytest.fixture(scope="module")
def api_image() -> str:
    result = subprocess.run(
        ["docker", "image", "inspect", IMAGE],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            "Build marketplace-backend-platform:local before running integration tests."
        )
    return IMAGE


def _network() -> str:
    name = _token("network")
    _run(
        ["docker", "network", "create", "--label", "marketplace-db-test=1", name],
        secrets_to_hide=[],
    )
    return name


def _wait_ready(container: str, secrets_to_hide: list[str]) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = _output(
            [
                "docker",
                "exec",
                container,
                "pg_isready",
                "-h",
                "127.0.0.1",
                "-p",
                "5432",
                "-U",
                "marketplace_admin",
                "-d",
                "marketplace",
            ],
            secrets_to_hide=secrets_to_hide,
        )
        if result.returncode == 0:
            return
        time.sleep(1)
    logs = _output(["docker", "logs", container], secrets_to_hide=secrets_to_hide)
    raise AssertionError(_redact(f"{logs.stdout}\n{logs.stderr}", secrets_to_hide)[-4000:])


def _start_postgres(
    *,
    network: str,
    admin_password: str,
    app_password: str,
    migration_password: str | None,
    init: bool,
    publish: bool,
    secrets_to_hide: list[str],
) -> str:
    volume = _token("volume")
    container = _token("container")
    disposable = {
        "POSTGRES_PASSWORD": admin_password,
        "APP_DB_PASSWORD": app_password,
    }
    _run(
        ["docker", "volume", "create", "--label", "marketplace-db-test=1", volume],
        secrets_to_hide=secrets_to_hide,
    )
    args = [
        "docker",
        "run",
        "-d",
        "--name",
        container,
        "--network",
        network,
        "--network-alias",
        "db",
        "--label",
        "marketplace-db-test=1",
        "-e",
        "POSTGRES_DB=marketplace",
        "-e",
        "POSTGRES_USER=marketplace_admin",
        "-e",
        "POSTGRES_PASSWORD",
        "-e",
        "APP_DB_PASSWORD",
        "-v",
        f"{volume}:/var/lib/postgresql",
        "-v",
        f"{SCRIPT}:/opt/provision-app-role.sh:ro",
        "-v",
        f"{PASSWORD_LIB}:/usr/local/bin/migration-password-file.sh:ro",
        "-v",
        f"{APP_VALIDATOR}:/usr/local/bin/validate-app-role.sh:ro",
        "-v",
        f"{MIGRATION_VALIDATOR}:/usr/local/bin/validate-migration-role.sh:ro",
        "-v",
        f"{BOUNDARY_VALIDATOR}:/usr/local/bin/validate-migration-boundary.sh:ro",
    ]
    if publish:
        args.extend(["-p", "127.0.0.1::5432"])
    if migration_password is not None:
        disposable["MARKETPLACE_MIGRATION_DB_PASSWORD"] = migration_password
        disposable["MARKETPLACE_MIGRATION_DB_USER"] = "marketplace_migrator"
        args.extend(
            [
                "-e",
                "MARKETPLACE_MIGRATION_DB_PASSWORD",
                "-e",
                "MARKETPLACE_MIGRATION_DB_USER",
            ]
        )
    if init:
        args.extend(
            ["-v", f"{SCRIPT}:/docker-entrypoint-initdb.d/01-create-app-role.sh:ro"]
        )
    args.append(POSTGRES_IMAGE)
    _run(args, secrets_to_hide=secrets_to_hide, disposable_credentials=disposable)
    return container


def _local_sql(container: str, sql: str, secrets_to_hide: list[str]) -> str:
    result = _run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-U",
            "marketplace_admin",
            "-d",
            "marketplace",
            "-w",
            "-v",
            "ON_ERROR_STOP=1",
            "-t",
            "-A",
        ],
        input_text=sql,
        secrets_to_hide=secrets_to_hide,
    )
    return result.stdout.strip()


def _network_sql(
    network: str,
    user: str,
    password: str,
    sql: str,
    secrets_to_hide: list[str],
) -> subprocess.CompletedProcess[str]:
    return _output(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            network,
            "-e",
            "PGPASSWORD",
            POSTGRES_IMAGE,
            "psql",
            "-h",
            "db",
            "-p",
            "5432",
            "-U",
            user,
            "-d",
            "marketplace",
            "-w",
            "-v",
            "ON_ERROR_STOP=1",
            "-t",
            "-A",
            "-c",
            sql,
        ],
        secrets_to_hide=secrets_to_hide,
        disposable_credentials={"PGPASSWORD": password},
        timeout=60,
    )


def _assert_login(network: str, user: str, password: str, secrets_to_hide: list[str]) -> None:
    result = _network_sql(
        network,
        user,
        password,
        "SELECT current_user",
        secrets_to_hide,
    )
    assert result.returncode == 0, _redact(result.stderr, secrets_to_hide)
    assert result.stdout.strip() == user


def _assert_rejected(network: str, user: str, password: str, sql: str, secrets_to_hide: list[str]) -> None:
    result = _network_sql(network, user, password, sql, secrets_to_hide)
    assert result.returncode != 0
    message = result.stderr.lower()
    assert "permission denied" in message or "must be owner" in message


def _provision(container: str, migration_password: str, secrets_to_hide: list[str]) -> subprocess.CompletedProcess[str]:
    return _output(
        [
            "docker",
            "exec",
            "-e",
            "MARKETPLACE_MIGRATION_DB_PASSWORD",
            "-e",
            "MARKETPLACE_MIGRATION_DB_USER",
            container,
            "/opt/provision-app-role.sh",
        ],
        secrets_to_hide=secrets_to_hide,
        disposable_credentials={
            "MARKETPLACE_MIGRATION_DB_PASSWORD": migration_password,
            "MARKETPLACE_MIGRATION_DB_USER": "marketplace_migrator",
        },
    )


def _published_port(container: str, secrets_to_hide: list[str]) -> str:
    result = _run(
        ["docker", "port", container, "5432/tcp"],
        secrets_to_hide=secrets_to_hide,
    )
    match = re.search(r":(\d+)$", result.stdout.strip().splitlines()[-1])
    if match is None:
        raise AssertionError("published database port was not reported")
    return match.group(1)


def _alembic_env(host: str, port: str, password: str) -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        if name.startswith("MARKETPLACE_") or name == "ALEMBIC_CONFIG":
            env.pop(name)
    env.update(
        {
            "MARKETPLACE_DB_HOST": host,
            "MARKETPLACE_DB_PORT": port,
            "MARKETPLACE_DB_NAME": "marketplace",
            "MARKETPLACE_MIGRATION_DB_USER": "marketplace_migrator",
            "MARKETPLACE_MIGRATION_DB_PASSWORD": password,
        }
    )
    return env


def _alembic(
    args: list[str],
    *,
    config: Path,
    env: dict[str, str],
    secrets_to_hide: list[str],
    cwd: Path,
) -> subprocess.CompletedProcess[str]:
    return _output(
        ["uv", "run", "--project", str(REPO), "--locked", "alembic", "-c", str(config), *args],
        secrets_to_hide=secrets_to_hide,
        timeout=120,
        cwd=cwd,
        env=env,
    )


def _require_ok(result: subprocess.CompletedProcess[str], secrets_to_hide: list[str]) -> str:
    if result.returncode != 0:
        raise AssertionError(_redact(f"{result.stdout}\n{result.stderr}", secrets_to_hide)[-4000:])
    return result.stdout


def _container_alembic(
    network: str,
    image: str,
    args: list[str],
    password: str,
    secrets_to_hide: list[str],
) -> subprocess.CompletedProcess[str]:
    return _output(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            network,
            "-e",
            "MARKETPLACE_DB_HOST",
            "-e",
            "MARKETPLACE_DB_PORT",
            "-e",
            "MARKETPLACE_DB_NAME",
            "-e",
            "MARKETPLACE_MIGRATION_DB_USER",
            "-e",
            "MARKETPLACE_MIGRATION_DB_PASSWORD",
            image,
            "alembic",
            *args,
        ],
        secrets_to_hide=secrets_to_hide,
        disposable_credentials={
            "MARKETPLACE_DB_HOST": "db",
            "MARKETPLACE_DB_PORT": "5432",
            "MARKETPLACE_DB_NAME": "marketplace",
            "MARKETPLACE_MIGRATION_DB_USER": "marketplace_migrator",
            "MARKETPLACE_MIGRATION_DB_PASSWORD": password,
        },
        timeout=120,
    )


def _version_names() -> set[str]:
    return {path.name for path in VERSIONS.iterdir()}


def _write_script_copy(directory: Path, *, failing: bool) -> Path:
    source = REPO / "src" / "marketplace" / "migrations"
    target = directory / "migrations"
    versions = target / "versions"
    versions.mkdir(parents=True)
    for name in ("env.py", "script.py.mako", "__init__.py"):
        (target / name).write_text((source / name).read_text(encoding="utf-8"), encoding="utf-8")
    for revision in VERSIONS.glob("*.py"):
        (versions / revision.name).write_text(
            revision.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    if failing:
        (versions / "c0ffee00dead_intentional_failure.py").write_text(
            _FAILING_REVISION,
            encoding="utf-8",
        )
    config = directory / "pyproject.toml"
    config.write_text(
        f'[tool.alembic]\nscript_location = "{target}"\n',
        encoding="utf-8",
    )
    return config


def test_image_discovers_migrations_without_a_database(api_image: str) -> None:
    identity = _run(
        [*"docker run --rm --entrypoint python".split(), api_image, "-c", "import os; print(os.getuid(), os.getgid())"],
        secrets_to_hide=[],
    )
    assert identity.stdout.strip() == "10001 10001"
    resources = _run(
        [
            *"docker run --rm --entrypoint python".split(),
            api_image,
            "-c",
            (
                "import importlib.resources as resources\n"
                "root = resources.files('marketplace.migrations')\n"
                "names = ['env.py', 'script.py.mako', 'runtime.py',"
                " 'versions/f79ba87e0579_establish_marketplace_migration_history.py',"
                " 'versions/b7e4c19a2d80_create_customers_table.py',"
                " 'versions/c8a3f17e4b20_create_sellers_table.py',"
                " 'versions/c4990db767cd_create_products_table.py']\n"
                "missing = [name for name in names if not root.joinpath(name).is_file()]\n"
                "print('ok' if not missing else ','.join(missing))\n"
            ),
        ],
        secrets_to_hide=[],
    )
    assert resources.stdout.strip() == "ok"
    heads = _run(
        ["docker", "run", "--rm", api_image, "alembic", "heads"],
        secrets_to_hide=[],
    )
    history = _run(
        ["docker", "run", "--rm", api_image, "alembic", "history"],
        secrets_to_hide=[],
    )
    sql = _run(
        ["docker", "run", "--rm", api_image, "alembic", "upgrade", "head", "--sql"],
        secrets_to_hide=[],
    )
    assert HEAD in heads.stdout
    assert BASELINE in history.stdout and CUSTOMERS in history.stdout
    assert SELLERS in history.stdout
    assert HEAD in history.stdout
    assert HEAD in sql.stdout
    assert "marketplace.alembic_version" in sql.stdout
    assert "marketplace.customers" in sql.stdout
    assert "marketplace.sellers" in sql.stdout
    assert "marketplace.products" in sql.stdout
    owner = _run(
        [
            *"docker run --rm --entrypoint python".split(),
            api_image,
            "-c",
            "import os, shutil; print(os.stat('/opt/venv').st_uid, shutil.which('uv'))",
        ],
        secrets_to_hide=[],
    )
    assert owner.stdout.strip() == "0 None"


def test_fresh_provision_authentication_and_privileges() -> None:
    admin_password = "admin-fresh-provision"
    app_password = "app-fresh-provision"
    hidden = [admin_password, app_password, MIGRATION_PASSWORD]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=MIGRATION_PASSWORD,
        init=True,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _assert_login(network, "marketplace_app", app_password, hidden)
    _assert_login(network, "marketplace_migrator", MIGRATION_PASSWORD, hidden)
    assert _local_sql(
        container,
        """
        SELECT rolname || ':' || rolcanlogin || ':' || rolsuper || ':' || rolcreatedb
          || ':' || rolcreaterole || ':' || rolreplication || ':' || rolbypassrls
        FROM pg_roles
        WHERE rolname IN ('marketplace_app', 'marketplace_migrator')
        ORDER BY rolname;
        """,
        hidden,
    ).splitlines() == [
        "marketplace_app:true:false:false:false:false:false",
        "marketplace_migrator:true:false:false:false:false:false",
    ]
    assert _local_sql(
        container,
        """
        SELECT count(*)
        FROM pg_auth_members membership
        JOIN pg_roles member ON member.oid = membership.member
        WHERE member.rolname IN ('marketplace_app', 'marketplace_migrator');
        """,
        hidden,
    ) == "0"
    assert _local_sql(
        container,
        """
        SELECT pg_catalog.pg_get_userbyid(datdba)
        FROM pg_database WHERE datname = current_database();
        """,
        hidden,
    ) == "marketplace_admin"
    assert "marketplace_migrator" in _local_sql(
        container,
        """
        SELECT pg_catalog.array_to_string(datacl, ',')
        FROM pg_database WHERE datname = current_database();
        """,
        hidden,
    )
    assert _local_sql(
        container,
        """
        SELECT owner_role.rolname
        FROM pg_namespace namespace
        JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "marketplace_migrator"
    privileges = _local_sql(
        container,
        """
        SELECT has_schema_privilege('marketplace_app', 'marketplace', 'USAGE')
          || ' ' || has_schema_privilege('marketplace_app', 'marketplace', 'CREATE')
          || ' ' || has_schema_privilege('marketplace_migrator', 'marketplace', 'CREATE')
          || ' ' || has_schema_privilege('marketplace_app', 'public', 'CREATE')
          || ' ' || has_schema_privilege('marketplace_migrator', 'public', 'CREATE')
          || ' ' || has_database_privilege('marketplace_app', current_database(), 'CREATE')
          || ' ' || has_database_privilege('marketplace_migrator', current_database(), 'CREATE');
        """,
        hidden,
    )
    assert privileges == "true false true false false false false"
    assert _local_sql(
        container,
        """
        SELECT count(*)
        FROM pg_default_acl default_acl
        JOIN pg_namespace namespace ON namespace.oid = default_acl.defaclnamespace
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "0"
    boundary = _run(
        ["docker", "exec", container, "/usr/local/bin/validate-migration-boundary.sh"],
        secrets_to_hide=hidden,
    )
    assert boundary.stdout.strip() == "ok"
    _local_sql(
        container,
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('row-1');",
        hidden,
    )
    repeated = _provision(container, MIGRATION_PASSWORD, hidden)
    assert repeated.returncode == 0, _redact(repeated.stderr, hidden)
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "row-1"
    _assert_rejected(
        network,
        "marketplace_app",
        app_password,
        "CREATE TABLE marketplace.app_denied (id integer)",
        hidden,
    )
    _assert_rejected(
        network,
        "marketplace_app",
        app_password,
        "CREATE TABLE public.app_denied (id integer)",
        hidden,
    )
    _assert_rejected(
        network,
        "marketplace_app",
        app_password,
        "ALTER SCHEMA marketplace RENAME TO marketplace_renamed",
        hidden,
    )
    _assert_rejected(
        network,
        "marketplace_migrator",
        MIGRATION_PASSWORD,
        "CREATE SCHEMA not_allowed",
        hidden,
    )
    created = _network_sql(
        network,
        "marketplace_migrator",
        MIGRATION_PASSWORD,
        "BEGIN; CREATE TABLE marketplace.ddl_probe (id integer); ROLLBACK;",
        hidden,
    )
    assert created.returncode == 0, _redact(created.stderr, hidden)
    assert _local_sql(
        container,
        "SELECT to_regclass('marketplace.ddl_probe') IS NULL;",
        hidden,
    ) == "t"
    _local_sql(container, "GRANT CREATE ON SCHEMA marketplace TO marketplace_app;", hidden)
    denied = _provision(container, MIGRATION_PASSWORD, hidden)
    assert denied.returncode != 0
    details = _redact(denied.stderr, hidden)
    assert "app-schema-create" in details
    assert "Nothing was revoked." in details
    assert _local_sql(
        container,
        "SELECT has_schema_privilege('marketplace_app', 'marketplace', 'CREATE');",
        hidden,
    ) == "t"


def test_existing_volume_provision_preserves_rows_and_repeats() -> None:
    admin_password = "admin-existing-volume"
    app_password = "app-existing-volume"
    hidden = [admin_password, app_password, MIGRATION_PASSWORD]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _local_sql(
        container,
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('kept-row');",
        hidden,
    )
    first = _provision(container, MIGRATION_PASSWORD, hidden)
    assert first.returncode == 0, _redact(first.stderr, hidden)
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    second = _provision(container, MIGRATION_PASSWORD, hidden)
    assert second.returncode == 0, _redact(second.stderr, hidden)
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    _assert_login(network, "marketplace_migrator", MIGRATION_PASSWORD, hidden)


def test_incompatible_migration_state_is_left_unchanged() -> None:
    admin_password = "admin-incompatible"
    app_password = "app-incompatible"
    original_password = "original-migrator-password"
    attempted_password = "attempted-migrator-password"
    hidden = [admin_password, app_password, original_password, attempted_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _local_sql(
        container,
        "CREATE ROLE marketplace_migrator WITH LOGIN SUPERUSER PASSWORD 'original-migrator-password';"
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('still-there');",
        hidden,
    )
    conflict = _provision(container, attempted_password, hidden)
    assert conflict.returncode != 0
    assert "do not match the migration login" in conflict.stderr
    assert _local_sql(
        container,
        "SELECT rolsuper FROM pg_roles WHERE rolname = 'marketplace_migrator';",
        hidden,
    ) == "t"
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "still-there"
    _assert_login(network, "marketplace_migrator", original_password, hidden)
    rejected = _network_sql(
        network,
        "marketplace_migrator",
        attempted_password,
        "SELECT 1",
        hidden,
    )
    assert rejected.returncode != 0

    _local_sql(container, "DROP ROLE marketplace_migrator;", hidden)
    created = _provision(container, original_password, hidden)
    assert created.returncode == 0, _redact(created.stderr, hidden)
    _local_sql(container, "GRANT pg_monitor TO marketplace_migrator;", hidden)
    membership = _provision(container, original_password, hidden)
    assert membership.returncode != 0
    assert "do not match the migration login" in membership.stderr
    assert _local_sql(
        container,
        """
        SELECT count(*)
        FROM pg_auth_members membership
        JOIN pg_roles member ON member.oid = membership.member
        JOIN pg_roles granted ON granted.oid = membership.roleid
        WHERE member.rolname = 'marketplace_migrator'
          AND granted.rolname = 'pg_monitor';
        """,
        hidden,
    ) == "1"

    schema_network = _network()
    schema_container = _start_postgres(
        network=schema_network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(schema_container, hidden)
    _local_sql(
        schema_container,
        "CREATE SCHEMA marketplace AUTHORIZATION marketplace_admin;"
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('schema-row');",
        hidden,
    )
    owned = _provision(schema_container, original_password, hidden)
    assert owned.returncode != 0
    assert "is not owned by marketplace_migrator" in owned.stderr
    assert _local_sql(
        schema_container,
        "SELECT count(*) FROM pg_roles WHERE rolname = 'marketplace_migrator';",
        hidden,
    ) == "0"
    assert _local_sql(
        schema_container,
        """
        SELECT owner_role.rolname
        FROM pg_namespace namespace
        JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "marketplace_admin"
    assert _local_sql(schema_container, "SELECT note FROM public.kept;", hidden) == "schema-row"


def test_migration_cycle_rollback_and_autogenerate(api_image: str) -> None:
    admin_password = "admin-migration-cycle"
    app_password = "app-migration-cycle"
    migration_password = "cycle-migration-password"
    hidden = [admin_password, app_password, migration_password]
    before = _version_names()
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=migration_password,
        init=True,
        publish=True,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _local_sql(
        container,
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('committed');",
        hidden,
    )
    port = _published_port(container, hidden)
    with tempfile.TemporaryDirectory() as raw_directory:
        work = Path(raw_directory)
        env = _alembic_env("127.0.0.1", port, migration_password)
        config = REPO / "pyproject.toml"
        offline = _alembic(
            ["upgrade", "head", "--sql"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert offline.returncode == 0, _redact(offline.stderr, hidden)
        assert "marketplace.alembic_version" in offline.stdout
        assert migration_password not in offline.stdout
        heads_before = _require_ok(
            _alembic(["heads"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        history_before = _require_ok(
            _alembic(["history"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        assert HEAD in heads_before
        assert BASELINE in history_before and CUSTOMERS in history_before
        assert SELLERS in history_before
        assert HEAD in history_before
        upgraded = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert upgraded.returncode == 0, _redact(upgraded.stderr, hidden)
        current = _require_ok(
            _alembic(["current"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        heads = _require_ok(
            _alembic(["heads"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        assert HEAD in current and HEAD in heads
        checked = _require_ok(
            _alembic(["check"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        assert "No new upgrade operations detected." in checked
        repeated = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert repeated.returncode == 0, _redact(repeated.stderr, hidden)
        assert _local_sql(
            container,
            """
            SELECT owner_role.rolname || ' ' || version.version_num
            FROM marketplace.alembic_version AS version
            JOIN pg_class relation ON relation.relname = 'alembic_version'
            JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
            JOIN pg_roles owner_role ON owner_role.oid = relation.relowner
            WHERE namespace.nspname = 'marketplace';
            """,
            hidden,
        ) == f"marketplace_migrator {HEAD}"
        _assert_rejected(
            network,
            "marketplace_app",
            app_password,
            "SELECT version_num FROM marketplace.alembic_version",
            hidden,
        )
        downgraded = _alembic(
            ["downgrade", "-1"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert downgraded.returncode == 0, _redact(downgraded.stderr, hidden)
        at_sellers = _require_ok(
            _alembic(["current"], config=config, env=env, secrets_to_hide=hidden, cwd=work),
            hidden,
        )
        assert SELLERS in at_sellers
        assert HEAD not in at_sellers
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.products') IS NULL;",
            hidden,
        ) == "t"
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.sellers') IS NOT NULL;",
            hidden,
        ) == "t"
        to_base = _alembic(
            ["downgrade", "base"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert to_base.returncode == 0, _redact(to_base.stderr, hidden)
        restored_head = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert restored_head.returncode == 0, _redact(restored_head.stderr, hidden)
        for command in (
            ["current"],
            ["upgrade", "head"],
            ["downgrade", "-1"],
            ["downgrade", "base"],
            ["upgrade", "head"],
            ["check"],
            ["heads"],
        ):
            result = _container_alembic(network, api_image, command, migration_password, hidden)
            assert result.returncode == 0, _redact(f"{result.stdout}\n{result.stderr}", hidden)
        current_after = _require_ok(
            _container_alembic(network, api_image, ["current"], migration_password, hidden),
            hidden,
        )
        assert HEAD in current_after
        assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "committed"
        failing_config = _write_script_copy(work / "failure", failing=True)
        failed = _alembic(
            ["upgrade", "head"],
            config=failing_config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert failed.returncode != 0
        assert "intentional migration failure" in failed.stderr
        assert _local_sql(
            container,
            "SELECT to_regclass('marketplace.rollback_probe') IS NULL;",
            hidden,
        ) == "t"
        assert _local_sql(
            container,
            "SELECT version_num FROM marketplace.alembic_version;",
            hidden,
        ) == HEAD
        assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "committed"
        restored = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert restored.returncode == 0, _redact(restored.stderr, hidden)
        generated_config = _write_script_copy(work / "autogenerate", failing=False)
        generated = _alembic(
            ["revision", "--autogenerate", "-m", "probe"],
            config=generated_config,
            env=env,
            secrets_to_hide=hidden,
            cwd=work,
        )
        assert generated.returncode == 0, _redact(generated.stderr, hidden)
        existing_revisions = {path.name for path in VERSIONS.glob("*.py")}
        drafts = [
            path
            for path in (work / "autogenerate" / "migrations" / "versions").glob("*.py")
            if path.name not in existing_revisions
        ]
        assert len(drafts) == 1
        draft = drafts[0].read_text(encoding="utf-8")
        assert "op.create_table" not in draft
        assert "op.drop_table" not in draft
        assert _version_names() == before


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _scrubbed_compose_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        if name.startswith("POSTGRES_") or name.startswith("MARKETPLACE_") or name == "APP_DB_PASSWORD":
            env.pop(name, None)
    return env


def test_compose_keeps_migration_credentials_out_of_the_api(api_image: str) -> None:
    del api_image
    admin_password = "admin-compose-isolation"
    app_password = "app-compose-isolation"
    migration_password = " \tkeep$one$$two${DEFINED_NOT_THIS}${UNDEF_ALSO}100% 'q\"\\end\t "
    wrong_password = "wrong-migration-password"
    hidden = [admin_password, app_password, migration_password, wrong_password]
    project = f"marketplace-dbtest-compose-{uuid.uuid4().hex[:10]}"
    with tempfile.TemporaryDirectory() as raw_directory:
        directory = Path(raw_directory)
        compose_env = directory / "compose.env"
        compose_env.write_text(
            "\n".join(
                [
                    "POSTGRES_DB=marketplace",
                    "POSTGRES_USER=marketplace_admin",
                    f"POSTGRES_PASSWORD={admin_password}",
                    f"APP_DB_PASSWORD={app_password}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        os.chmod(compose_env, 0o600)
        secret = directory / "migration-password"
        secret.write_bytes(migration_password.encode() + b"\n")
        os.chmod(secret, 0o600)
        wrong_secret = directory / "wrong-password"
        wrong_secret.write_bytes(wrong_password.encode() + b"\n")
        os.chmod(wrong_secret, 0o600)
        port = _free_port()
        db_port = _free_port()
        migration_file = REPO / "compose.migration.yaml"
        alembic_file = REPO / "compose.alembic.yaml"
        override = directory / "compose.override.yml"
        override.write_text(
            "\n".join(
                [
                    "services:",
                    "  db:",
                    "    environment:",
                    "      DEFINED_NOT_THIS: expanded-value",
                    "    ports: !override",
                    f'      - "127.0.0.1:{db_port}:5432"',
                    "  api:",
                    f"    image: {IMAGE}",
                    "    pull_policy: never",
                    "    environment:",
                    "      DEFINED_NOT_THIS: expanded-value",
                    "    ports: !override",
                    f'      - "127.0.0.1:{port}:8000"',
                    "secrets:",
                    "  marketplace_migration_db_password:",
                    f'    file: "{secret}"',
                    "",
                ]
            ),
            encoding="utf-8",
        )
        wrong_override = directory / "compose.wrong.yml"
        wrong_override.write_text(
            "\n".join(
                [
                    "secrets:",
                    "  marketplace_migration_db_password:",
                    f'    file: "{wrong_secret}"',
                    "",
                ]
            ),
            encoding="utf-8",
        )
        _owned("compose", f"{compose_env}|{project}")

        def compose(args: list[str], *files: Path, timeout: int = 180) -> subprocess.CompletedProcess[str]:
            command = [
                "docker",
                "compose",
                "-p",
                project,
                "--env-file",
                str(compose_env),
                "-f",
                str(REPO / "compose.yaml"),
            ]
            for file in files:
                command.extend(["-f", str(file)])
            command.extend(args)
            return subprocess.run(
                command,
                text=True,
                capture_output=True,
                timeout=timeout,
                cwd=REPO,
                env=_scrubbed_compose_env(),
                check=False,
            )

        stack = (migration_file, override)
        started = compose(["up", "-d", "--wait", "--no-build"], *stack, timeout=240)
        assert started.returncode == 0, _redact(f"{started.stdout}\n{started.stderr}", hidden)
        api_id = compose(["ps", "-q", "api"], *stack).stdout.strip()
        db_id = compose(["ps", "-q", "db"], *stack).stdout.strip()
        absent = _output(
            [
                "docker",
                "exec",
                api_id,
                "sh",
                "-c",
                "test -z \"${MARKETPLACE_MIGRATION_DB_PASSWORD+x}\" && "
                "test -z \"${MARKETPLACE_MIGRATION_DB_PASSWORD_FILE+x}\" && "
                "test ! -e /run/secrets/marketplace_migration_db_password && "
                "test ! -e /run/marketplace/migration_db_password",
            ],
            secrets_to_hide=hidden,
        )
        assert absent.returncode == 0
        copied = _output(
            [
                "docker",
                "exec",
                db_id,
                "sh",
                "-c",
                "test -z \"${MARKETPLACE_MIGRATION_DB_PASSWORD+x}\" && "
                "test \"$MARKETPLACE_MIGRATION_DB_PASSWORD_FILE\" = /run/marketplace/migration_db_password && "
                "test \"$(stat -c %a /run/marketplace/migration_db_password)\" = 400 && "
                "test \"$(stat -c %u /run/marketplace/migration_db_password)\" = \"$(id -u postgres)\"",
            ],
            secrets_to_hide=hidden,
        )
        assert copied.returncode == 0, _redact(copied.stderr, hidden)
        readable = _output(
            [
                "docker",
                "exec",
                "-u",
                "postgres",
                db_id,
                "test",
                "-r",
                "/run/marketplace/migration_db_password",
            ],
            secrets_to_hide=hidden,
        )
        assert readable.returncode == 0
        same_bytes = _output(
            [
                "docker",
                "exec",
                "-i",
                db_id,
                "cmp",
                "-s",
                "-",
                "/run/marketplace/migration_db_password",
            ],
            secrets_to_hide=hidden,
            input_text=migration_password + "\n",
        )
        assert same_bytes.returncode == 0, _redact(same_bytes.stderr, hidden)
        deadline = time.monotonic() + 30
        body = b""
        last_error = ""
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/info", timeout=2) as response:
                    body = response.read()
                    break
            except Exception as exc:
                last_error = str(exc)
                time.sleep(1)
        else:
            raise AssertionError(last_error)
        assert body == b'{"service":"marketplace-backend-platform","api_version":"v1"}'
        marked = compose(
            [
                "exec",
                "-T",
                "db",
                "psql",
                "-U",
                "marketplace_admin",
                "-d",
                "marketplace",
                "-w",
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('compose-row');",
            ],
            *stack,
        )
        assert marked.returncode == 0, _redact(marked.stderr, hidden)
        run_files = (migration_file, alembic_file, override)
        upgraded = compose(
            ["run", "--rm", "-T", "api", "alembic", "upgrade", "head"],
            *run_files,
            timeout=180,
        )
        assert upgraded.returncode == 0, _redact(f"{upgraded.stdout}\n{upgraded.stderr}", hidden)
        current = compose(
            ["run", "--rm", "-T", "api", "alembic", "current"],
            *run_files,
        )
        heads = compose(
            ["run", "--rm", "-T", "api", "alembic", "heads"],
            *run_files,
        )
        assert current.returncode == 0 and heads.returncode == 0
        assert HEAD in current.stdout and HEAD in heads.stdout
        assert migration_password not in current.stdout and migration_password not in heads.stdout
        repeated = compose(
            ["run", "--rm", "-T", "api", "alembic", "upgrade", "head"],
            *run_files,
        )
        assert repeated.returncode == 0, _redact(repeated.stderr, hidden)
        host_env = _scrubbed_compose_env()
        for name in list(host_env):
            if name.startswith("MARKETPLACE_") or name == "ALEMBIC_CONFIG":
                host_env.pop(name, None)
        host_env.update(
            {
                "DEFINED_NOT_THIS": "expanded-value",
                "MARKETPLACE_DB_HOST": "127.0.0.1",
                "MARKETPLACE_DB_PORT": str(db_port),
                "MARKETPLACE_DB_NAME": "marketplace",
                "MARKETPLACE_MIGRATION_DB_USER": "marketplace_migrator",
                "MARKETPLACE_MIGRATION_DB_PASSWORD_FILE": str(secret),
            }
        )
        host_current = _alembic(
            ["current"],
            config=REPO / "pyproject.toml",
            env=host_env,
            secrets_to_hide=hidden,
            cwd=directory,
        )
        assert host_current.returncode == 0, _redact(
            f"{host_current.stdout}\n{host_current.stderr}",
            hidden,
        )
        assert HEAD in host_current.stdout
        assert migration_password not in host_current.stdout
        assert migration_password not in host_current.stderr
        identity = compose(
            [
                "run",
                "--rm",
                "-T",
                "api",
                "python",
                "-c",
                "import os, stat; p='/run/marketplace/migration_db_password'; "
                "print(os.getuid(), os.getgid()); "
                "print(oct(os.stat(p).st_mode & 0o777)); "
                "print(os.environ['MARKETPLACE_MIGRATION_DB_PASSWORD_FILE'])",
            ],
            *run_files,
        )
        assert identity.returncode == 0, _redact(f"{identity.stdout}\n{identity.stderr}", hidden)
        assert identity.stdout.splitlines() == [
            "10001 10001",
            "0o400",
            "/run/marketplace/migration_db_password",
        ]
        rejected = compose(
            ["run", "--rm", "-T", "api", "alembic", "current"],
            *run_files,
            wrong_override,
            timeout=180,
        )
        assert rejected.returncode != 0
        rejected_text = rejected.stdout + rejected.stderr
        assert migration_password not in rejected_text
        assert wrong_password not in rejected_text
        refused = compose(
            ["run", "--rm", "-T", "api", "uvicorn", "marketplace.main:app", "--help"],
            *run_files,
            timeout=30,
        )
        assert refused.returncode != 0
        assert "does not start the API server" in refused.stderr
        assert migration_password not in refused.stdout + refused.stderr
        still_absent = _output(
            [
                "docker",
                "exec",
                api_id,
                "sh",
                "-c",
                "test -z \"${MARKETPLACE_MIGRATION_DB_PASSWORD+x}\" && "
                "test -z \"${MARKETPLACE_MIGRATION_DB_PASSWORD_FILE+x}\" && "
                "test ! -e /run/marketplace/migration_db_password",
            ],
            secrets_to_hide=hidden,
        )
        assert still_absent.returncode == 0
        reprovisioned = compose(
            ["exec", "-T", "db", "/docker-entrypoint-initdb.d/01-create-app-role.sh"],
            *stack,
        )
        assert reprovisioned.returncode == 0, _redact(reprovisioned.stderr, hidden)
        kept = compose(
            [
                "exec",
                "-T",
                "db",
                "psql",
                "-U",
                "marketplace_admin",
                "-d",
                "marketplace",
                "-w",
                "-t",
                "-A",
                "-c",
                "SELECT note FROM public.kept;",
            ],
            *stack,
        )
        assert kept.returncode == 0
        assert kept.stdout.strip() == "compose-row"


def _probe_metadata(*names: str, note_type: type[Text] | type[Integer] = Text) -> MetaData:
    metadata = MetaData(schema=MARKETPLACE_SCHEMA, naming_convention=NAMING_CONVENTION)
    for name in names:
        Table(
            name,
            metadata,
            Column("id", Integer, primary_key=True),
            Column("note", note_type(), nullable=False),
        )
    return metadata


def _migration_engine(port: str, password: str):
    settings = MigrationSettings(
        _env_file=None,
        db_host="127.0.0.1",
        db_port=int(port),
        db_name="marketplace",
        migration_db_user="marketplace_migrator",
        migration_db_password=password,
    )
    return create_migration_engine(settings)


def _session_search_path(engine) -> tuple[str, str]:
    with engine.connect() as connection:
        current = connection.execute(text("SELECT current_schema()")).scalar_one()
        path = connection.execute(text("SHOW search_path")).scalar_one()
    return str(current), str(path)


def _raw_current_schema(port: str, password: str) -> str:
    with psycopg.connect(
        host="127.0.0.1",
        port=int(port),
        dbname="marketplace",
        user="marketplace_migrator",
        password=password,
        connect_timeout=5,
    ) as connection:
        row = connection.execute("SELECT current_schema()").fetchone()
    if row is None or row[0] is None:
        raise AssertionError("current_schema() returned no value")
    return str(row[0])


def _autogenerate_ops(engine, metadata: MetaData) -> list[str]:
    options = migration_context_options()
    options["target_metadata"] = metadata
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts=options)
        script = produce_migrations(context, metadata)
    rendered: list[str] = []
    upgrade_ops = script.upgrade_ops
    if upgrade_ops is None:
        return rendered
    for op in upgrade_ops.ops:
        schema = getattr(op, "schema", None) or ""
        table = getattr(op, "table_name", "")
        if isinstance(op, ops.ModifyTableOps):
            children = [
                f"{type(child).__name__}:{getattr(child, 'column_name', '')}"
                for child in op.ops
            ]
            rendered.append(f"modify:{schema}.{table}:{','.join(children)}")
        elif isinstance(op, ops.CreateTableOp):
            rendered.append(f"create:{schema}.{table}")
        elif isinstance(op, ops.DropTableOp):
            rendered.append(f"drop:{schema}.{table}")
        else:
            rendered.append(f"{type(op).__name__}:{schema}.{table}")
    return rendered


def _boundary_result(container: str, hidden: list[str], *args: str) -> subprocess.CompletedProcess[str]:
    return _output(
        ["docker", "exec", container, "/usr/local/bin/validate-migration-boundary.sh", *args],
        secrets_to_hide=hidden,
    )


def _assert_boundary(container: str, hidden: list[str], expected: str, *args: str) -> None:
    result = _boundary_result(container, hidden, *args)
    assert result.stdout.strip() == expected
    enforced = bool(args) and args[0] in {"--require", "--preflight"}
    if expected == "ok" or not enforced:
        assert result.returncode == 0, _redact(f"{result.stdout}\n{result.stderr}", hidden)
    else:
        assert result.returncode != 0
        assert "Nothing was revoked." in result.stderr


def test_schema_reflection_detects_marketplace_drift_for_both_search_paths() -> None:
    admin_password = "admin-schema-reflection"
    app_password = "app-schema-reflection"
    migration_password = "reflect-migration-password"
    hidden = [admin_password, app_password, migration_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=migration_password,
        init=True,
        publish=True,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    port = _published_port(container, hidden)
    database_config = _local_sql(
        container,
        """
        SELECT coalesce((
          SELECT setconfig::text
          FROM pg_db_role_setting
          WHERE setdatabase = (SELECT oid FROM pg_database WHERE datname = current_database())
            AND setrole = 0
        ), '');
        """,
        hidden,
    )
    with tempfile.TemporaryDirectory() as raw_directory:
        env = _alembic_env("127.0.0.1", port, migration_password)
        config = REPO / "pyproject.toml"
        upgraded = _alembic(
            ["upgrade", "head"],
            config=config,
            env=env,
            secrets_to_hide=hidden,
            cwd=Path(raw_directory),
        )
        assert upgraded.returncode == 0, _redact(upgraded.stderr, hidden)

        _local_sql(
            container,
            "CREATE TABLE public.public_noise (id integer);"
            "CREATE SCHEMA custom_noise;"
            "CREATE TABLE custom_noise.custom_noise (id integer);",
            hidden,
        )
        _local_sql(container, "ALTER ROLE marketplace_migrator RESET search_path;", hidden)
        engine = _migration_engine(port, migration_password)
        try:
            assert _session_search_path(engine) == ("public", "public")
            assert _raw_current_schema(port, migration_password) == "public"
            clean = _alembic(
                ["check"],
                config=config,
                env=env,
                secrets_to_hide=hidden,
                cwd=Path(raw_directory),
            )
            assert clean.returncode == 0, _redact(f"{clean.stdout}\n{clean.stderr}", hidden)
            assert "No new upgrade operations detected." in clean.stdout

            _local_sql(container, "CREATE TABLE marketplace.drift (id integer);", hidden)
            ordinary = _alembic(
                ["check"],
                config=config,
                env=env,
                secrets_to_hide=hidden,
                cwd=Path(raw_directory),
            )
            ordinary_output = f"{ordinary.stdout}\n{ordinary.stderr}"
            assert ordinary.returncode != 0
            assert "drift" in ordinary_output
            assert "alembic_version" not in ordinary_output

            _local_sql(
                container,
                "ALTER ROLE marketplace_migrator SET search_path TO marketplace, public;",
                hidden,
            )
            role_config = _local_sql(
                container,
                "SELECT coalesce(rolconfig::text, '') FROM pg_roles WHERE rolname = 'marketplace_migrator';",
                hidden,
            )
            assert "search_path=marketplace, public" in role_config
            assert _raw_current_schema(port, migration_password) == "marketplace"
            assert _session_search_path(engine) == ("public", "public")
            pinned = _alembic(
                ["check"],
                config=config,
                env=env,
                secrets_to_hide=hidden,
                cwd=Path(raw_directory),
            )
            pinned_output = f"{pinned.stdout}\n{pinned.stderr}"
            assert pinned.returncode != 0
            assert "drift" in pinned_output
            assert "alembic_version" not in pinned_output
            assert (
                _local_sql(
                    container,
                    "SELECT coalesce(rolconfig::text, '') FROM pg_roles WHERE rolname = 'marketplace_migrator';",
                    hidden,
                )
                == role_config
            )
            assert (
                _local_sql(
                    container,
                    """
                    SELECT coalesce((
                      SELECT setconfig::text
                      FROM pg_db_role_setting
                      WHERE setdatabase = (SELECT oid FROM pg_database WHERE datname = current_database())
                        AND setrole = 0
                    ), '');
                    """,
                    hidden,
                )
                == database_config
            )

            empty = MetaData(schema=MARKETPLACE_SCHEMA)
            assert set(_autogenerate_ops(engine, empty)) == {
                "drop:marketplace.drift",
                "drop:marketplace.customers",
                "drop:marketplace.sellers",
                "drop:marketplace.products",
                "modify:marketplace.products:DropIndexOp:",
            }
            _local_sql(
                container,
                """
                CREATE TABLE marketplace.orders (
                  id integer NOT NULL,
                  note text NOT NULL,
                  CONSTRAINT pk_orders PRIMARY KEY (id)
                );
                """,
                hidden,
            )
            matching = _probe_metadata("orders")
            assert set(_autogenerate_ops(engine, matching)) == {
                "drop:marketplace.drift",
                "drop:marketplace.customers",
                "drop:marketplace.sellers",
                "drop:marketplace.products",
                "modify:marketplace.products:DropIndexOp:",
            }
            _local_sql(container, "DROP TABLE marketplace.drift;", hidden)
            assert set(_autogenerate_ops(engine, matching)) == {
                "drop:marketplace.customers",
                "drop:marketplace.sellers",
                "drop:marketplace.products",
                "modify:marketplace.products:DropIndexOp:",
            }
            missing = _probe_metadata("orders", "shipments")
            assert set(_autogenerate_ops(engine, missing)) == {
                "drop:marketplace.customers",
                "drop:marketplace.sellers",
                "drop:marketplace.products",
                "modify:marketplace.products:DropIndexOp:",
                "create:marketplace.shipments",
            }
            changed = _probe_metadata("orders", note_type=Integer)
            changed_ops = _autogenerate_ops(engine, changed)
            assert set(changed_ops) == {
                "drop:marketplace.customers",
                "drop:marketplace.sellers",
                "drop:marketplace.products",
                "modify:marketplace.products:DropIndexOp:",
                "modify:marketplace.orders:AlterColumnOp:note",
            }
            assert all("alembic_version" not in op for op in changed_ops)
            assert _local_sql(
                container,
                "SELECT version_num FROM marketplace.alembic_version;",
                hidden,
            ) == HEAD
        finally:
            engine.dispose()


def _default_acl_text(container: str, hidden: list[str]) -> str:
    return _local_sql(
        container,
        """
        SELECT coalesce(string_agg(
          defaclrole::regrole::text || ':' || defaclnamespace::text || ':'
            || defaclobjtype::text || ':' || defaclacl::text,
          '|' ORDER BY defaclrole, defaclnamespace, defaclobjtype
        ), '')
        FROM pg_default_acl;
        """,
        hidden,
    )


def _reject_default(container: str, hidden: list[str], statement: str, expected: str) -> None:
    _local_sql(container, statement, hidden)
    before = _default_acl_text(container, hidden)
    _assert_boundary(container, hidden, expected)
    assert _local_sql(
        container,
        "SELECT to_regclass('marketplace.alembic_version') IS NULL;",
        hidden,
    ) == "t"
    _assert_boundary(container, hidden, expected, "--require")
    assert _default_acl_text(container, hidden) == before


def test_default_privileges_are_rejected_before_the_version_table() -> None:
    admin_password = "admin-default-privileges"
    app_password = "app-default-privileges"
    migration_password = "default-migration-password"
    hidden = [admin_password, app_password, migration_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=migration_password,
        init=True,
        publish=True,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _local_sql(
        container,
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('kept-row');",
        hidden,
    )
    _assert_boundary(container, hidden, "ok")
    assert _local_sql(
        container,
        "SELECT to_regclass('marketplace.alembic_version') IS NULL;",
        hidden,
    ) == "t"

    _local_sql(container, "GRANT CREATE ON DATABASE marketplace TO marketplace_app;", hidden)
    _assert_boundary(container, hidden, "database-create", "--require")
    denied = _provision(container, migration_password, hidden)
    assert denied.returncode != 0
    assert "database-create" in _redact(denied.stderr, hidden)
    assert "Nothing was revoked." in denied.stderr
    assert _local_sql(
        container,
        "SELECT has_database_privilege('marketplace_app', current_database(), 'CREATE');",
        hidden,
    ) == "t"
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    _local_sql(container, "REVOKE CREATE ON DATABASE marketplace FROM marketplace_app;", hidden)
    _assert_boundary(container, hidden, "ok")

    _reject_default(
        container,
        hidden,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "GRANT SELECT ON TABLES TO marketplace_app;",
        "default-table-privilege",
    )
    _local_sql(
        container,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "REVOKE SELECT ON TABLES FROM marketplace_app;",
        hidden,
    )
    _assert_boundary(container, hidden, "ok")

    _reject_default(
        container,
        hidden,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "GRANT MAINTAIN ON TABLES TO marketplace_app;",
        "default-table-privilege",
    )
    _local_sql(
        container,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "REVOKE MAINTAIN ON TABLES FROM marketplace_app;",
        hidden,
    )

    _reject_default(
        container,
        hidden,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "GRANT SELECT ON TABLES TO PUBLIC;",
        "default-table-privilege",
    )
    _local_sql(
        container,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "REVOKE SELECT ON TABLES FROM PUBLIC;",
        hidden,
    )

    _reject_default(
        container,
        hidden,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator IN SCHEMA marketplace "
        "GRANT INSERT ON TABLES TO marketplace_app;",
        "default-table-privilege",
    )
    _local_sql(
        container,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator IN SCHEMA marketplace "
        "REVOKE INSERT ON TABLES FROM marketplace_app;",
        hidden,
    )

    _reject_default(
        container,
        hidden,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "GRANT USAGE, SELECT ON SEQUENCES TO marketplace_app;",
        "default-sequence-privilege",
    )
    _local_sql(
        container,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator "
        "REVOKE USAGE, SELECT ON SEQUENCES FROM marketplace_app;",
        hidden,
    )
    _assert_boundary(container, hidden, "ok")

    _local_sql(
        container,
        """
        CREATE ROLE drift_creator NOLOGIN;
        CREATE ROLE drift_reader NOLOGIN;
        CREATE SCHEMA drift_schema;
        ALTER DEFAULT PRIVILEGES FOR ROLE drift_creator GRANT ALL ON TABLES TO marketplace_app;
        ALTER DEFAULT PRIVILEGES FOR ROLE drift_creator GRANT ALL ON SEQUENCES TO PUBLIC;
        ALTER DEFAULT PRIVILEGES FOR ROLE drift_creator IN SCHEMA marketplace
          GRANT ALL ON TABLES TO PUBLIC;
        ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator IN SCHEMA drift_schema
          GRANT SELECT ON TABLES TO marketplace_app;
        ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator
          GRANT SELECT ON TABLES TO drift_reader;
        """,
        hidden,
    )
    _assert_boundary(container, hidden, "ok")
    assert _local_sql(
        container,
        "SELECT to_regclass('marketplace.alembic_version') IS NULL;",
        hidden,
    ) == "t"

    port = _published_port(container, hidden)
    with tempfile.TemporaryDirectory() as raw_directory:
        upgraded = _alembic(
            ["upgrade", "head"],
            config=REPO / "pyproject.toml",
            env=_alembic_env("127.0.0.1", port, migration_password),
            secrets_to_hide=hidden,
            cwd=Path(raw_directory),
        )
        assert upgraded.returncode == 0, _redact(upgraded.stderr, hidden)
    _assert_boundary(container, hidden, "ok")
    _assert_rejected(
        network,
        "marketplace_app",
        app_password,
        "SELECT version_num FROM marketplace.alembic_version",
        hidden,
    )

    _local_sql(
        container,
        "GRANT SELECT ON marketplace.alembic_version TO marketplace_app;",
        hidden,
    )
    _assert_boundary(container, hidden, "version-privilege")
    _local_sql(
        container,
        "REVOKE SELECT ON marketplace.alembic_version FROM marketplace_app;",
        hidden,
    )
    _local_sql(
        container,
        "GRANT SELECT (version_num) ON marketplace.alembic_version TO marketplace_app;",
        hidden,
    )
    _assert_boundary(container, hidden, "version-privilege")
    _local_sql(
        container,
        "REVOKE SELECT (version_num) ON marketplace.alembic_version FROM marketplace_app;",
        hidden,
    )
    _local_sql(
        container,
        "GRANT MAINTAIN ON marketplace.alembic_version TO marketplace_app;",
        hidden,
    )
    _assert_boundary(container, hidden, "version-privilege")
    _local_sql(
        container,
        "REVOKE MAINTAIN ON marketplace.alembic_version FROM marketplace_app;",
        hidden,
    )
    _assert_boundary(container, hidden, "ok")
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"


def _public_database_privileges(container: str, hidden: list[str]) -> str:
    return _local_sql(
        container,
        """
        SELECT has_database_privilege('public', current_database(), 'CONNECT')
          || ' ' || has_database_privilege('public', current_database(), 'CREATE')
          || ' ' || has_database_privilege('public', current_database(), 'TEMPORARY');
        """,
        hidden,
    )


def _catalog_snapshot(container: str, hidden: list[str]) -> str:
    return _local_sql(
        container,
        """
        SELECT concat_ws(E'\\n',
          (SELECT count(*)::text FROM pg_roles WHERE rolname = 'marketplace_app'),
          (SELECT count(*)::text FROM pg_roles WHERE rolname = 'marketplace_migrator'),
          (SELECT coalesce(string_agg(rolname || ':' || rolsuper::text, ',' ORDER BY rolname), '')
           FROM pg_roles WHERE rolname IN ('marketplace_app', 'marketplace_migrator')),
          (SELECT count(*)::text FROM pg_namespace WHERE nspname = 'marketplace'),
          (SELECT coalesce(string_agg(nspname || ':' || pg_get_userbyid(nspowner), ','), '')
           FROM pg_namespace WHERE nspname = 'marketplace'),
          (SELECT coalesce(datacl::text, '') FROM pg_database WHERE datname = current_database()),
          (SELECT coalesce(string_agg(defaclrole::regrole::text || ':' || defaclnamespace::text
             || ':' || defaclobjtype::text || ':' || defaclacl::text, '|'
             ORDER BY defaclrole, defaclnamespace, defaclobjtype), '')
           FROM pg_default_acl),
          (SELECT note FROM public.kept)
        );
        """,
        hidden,
    )


def test_rejected_public_create_does_not_provision() -> None:
    admin_password = "admin-public-create"
    app_password = "app-public-create"
    hidden = [admin_password, app_password, MIGRATION_PASSWORD]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _local_sql(
        container,
        "GRANT CREATE ON SCHEMA public TO PUBLIC;"
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('kept-row');",
        hidden,
    )
    before = _catalog_snapshot(container, hidden)
    denied = _provision(container, MIGRATION_PASSWORD, hidden)
    assert denied.returncode != 0
    details = _redact(denied.stderr, hidden)
    assert "public-create" in details
    assert "Nothing was revoked." in details
    assert _catalog_snapshot(container, hidden) == before
    repeated = _provision(container, MIGRATION_PASSWORD, hidden)
    assert repeated.returncode != 0
    assert _catalog_snapshot(container, hidden) == before
    assert _local_sql(
        container,
        """
        SELECT EXISTS (
          SELECT 1
          FROM pg_namespace namespace
          CROSS JOIN LATERAL aclexplode(namespace.nspacl) AS acl
          WHERE namespace.nspname = 'public'
            AND acl.grantee = 0
            AND acl.privilege_type = 'CREATE'
        );
        """,
        hidden,
    ) == "t"
    _local_sql(container, "REVOKE CREATE ON SCHEMA public FROM PUBLIC;", hidden)
    accepted = _provision(container, MIGRATION_PASSWORD, hidden)
    assert accepted.returncode == 0, _redact(accepted.stderr, hidden)
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    _assert_login(network, "marketplace_app", app_password, hidden)
    _assert_login(network, "marketplace_migrator", MIGRATION_PASSWORD, hidden)
    assert _local_sql(
        container,
        """
        SELECT owner_role.rolname
        FROM pg_namespace namespace
        JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "marketplace_migrator"
    _assert_boundary(container, hidden, "ok")


def test_rejected_global_default_leaves_roles_and_rows() -> None:
    admin_password = "admin-global-default"
    app_password = "app-global-default"
    original_password = "original-migrator-password"
    hidden = [admin_password, app_password, original_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    _local_sql(
        container,
        "CREATE ROLE marketplace_migrator WITH LOGIN NOSUPERUSER NOCREATEDB "
        "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD 'original-migrator-password';"
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator GRANT SELECT ON TABLES TO PUBLIC;"
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('kept-row');",
        hidden,
    )
    before = _catalog_snapshot(container, hidden)
    denied = _provision(container, original_password, hidden)
    assert denied.returncode != 0
    details = _redact(denied.stderr, hidden)
    assert "default-table-privilege" in details
    assert "Nothing was revoked." in details
    assert _catalog_snapshot(container, hidden) == before
    _assert_login(network, "marketplace_migrator", original_password, hidden)
    repeated = _provision(container, original_password, hidden)
    assert repeated.returncode != 0
    assert _catalog_snapshot(container, hidden) == before
    assert _local_sql(
        container,
        "SELECT to_regclass('marketplace.alembic_version') IS NULL;",
        hidden,
    ) == "t"
    _local_sql(
        container,
        "ALTER DEFAULT PRIVILEGES FOR ROLE marketplace_migrator REVOKE SELECT ON TABLES FROM PUBLIC;",
        hidden,
    )
    accepted = _provision(container, original_password, hidden)
    assert accepted.returncode == 0, _redact(accepted.stderr, hidden)
    assert _catalog_snapshot(container, hidden) != before
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    assert _local_sql(
        container,
        "SELECT count(*) FROM pg_roles WHERE rolname = 'marketplace_app';",
        hidden,
    ) == "1"
    assert _local_sql(
        container,
        """
        SELECT owner_role.rolname
        FROM pg_namespace namespace
        JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "marketplace_migrator"
    _assert_login(network, "marketplace_migrator", original_password, hidden)
    _assert_login(network, "marketplace_app", app_password, hidden)
    _assert_boundary(container, hidden, "ok")
    assert _local_sql(
        container,
        "SELECT to_regclass('marketplace.alembic_version') IS NULL;",
        hidden,
    ) == "t"


def test_public_database_create_is_rejected_before_roles_exist() -> None:
    admin_password = "admin-public-db-create"
    app_password = "app-public-db-create"
    hidden = [admin_password, app_password, MIGRATION_PASSWORD]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    assert _local_sql(
        container,
        """
        SELECT (SELECT count(*) FROM pg_roles WHERE rolname = 'marketplace_app')
          || ' ' || (SELECT count(*) FROM pg_roles WHERE rolname = 'marketplace_migrator')
          || ' ' || (SELECT count(*) FROM pg_namespace WHERE nspname = 'marketplace')
          || ' ' || (
            SELECT datacl IS NULL FROM pg_database WHERE datname = current_database()
          );
        """,
        hidden,
        ) == "0 0 0 true"
    assert _public_database_privileges(container, hidden) == "true false true"
    _assert_boundary(container, hidden, "ok", "--preflight")
    _local_sql(
        container,
        "GRANT CREATE ON DATABASE marketplace TO PUBLIC;"
        "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('kept-row');",
        hidden,
    )
    assert _public_database_privileges(container, hidden) == "true true true"
    _assert_boundary(container, hidden, "database-create", "--preflight")
    before = _catalog_snapshot(container, hidden)
    denied = _provision(container, MIGRATION_PASSWORD, hidden)
    assert denied.returncode != 0
    details = _redact(denied.stderr, hidden)
    assert "database-create" in details
    assert "Nothing was revoked." in details
    assert _catalog_snapshot(container, hidden) == before
    assert _local_sql(
        container,
        """
        SELECT (SELECT count(*) FROM pg_roles WHERE rolname = 'marketplace_app')
          || ' ' || (SELECT count(*) FROM pg_roles WHERE rolname = 'marketplace_migrator')
          || ' ' || (SELECT count(*) FROM pg_namespace WHERE nspname = 'marketplace');
        """,
        hidden,
    ) == "0 0 0"
    repeated = _provision(container, MIGRATION_PASSWORD, hidden)
    assert repeated.returncode != 0
    assert "database-create" in _redact(repeated.stderr, hidden)
    assert _catalog_snapshot(container, hidden) == before
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    _local_sql(container, "REVOKE CREATE ON DATABASE marketplace FROM PUBLIC;", hidden)
    assert _public_database_privileges(container, hidden) == "true false true"
    _assert_boundary(container, hidden, "ok", "--preflight")
    accepted = _provision(container, MIGRATION_PASSWORD, hidden)
    assert accepted.returncode == 0, _redact(accepted.stderr, hidden)
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    assert _public_database_privileges(container, hidden) == "true false true"
    _assert_login(network, "marketplace_app", app_password, hidden)
    _assert_login(network, "marketplace_migrator", MIGRATION_PASSWORD, hidden)
    assert _local_sql(
        container,
        """
        SELECT owner_role.rolname
        FROM pg_namespace namespace
        JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "marketplace_migrator"
    _assert_boundary(container, hidden, "ok")


@pytest.mark.parametrize("existing_role", ["marketplace_app", "marketplace_migrator"])
def test_public_database_create_is_rejected_when_one_role_is_missing(existing_role: str) -> None:
    admin_password = f"admin-{existing_role}"
    app_password = f"app-{existing_role}"
    migration_password = f"migrator-{existing_role}"
    hidden = [admin_password, app_password, migration_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        migration_password=None,
        init=False,
        publish=False,
        secrets_to_hide=hidden,
    )
    _wait_ready(container, hidden)
    if existing_role == "marketplace_app":
        create_role = (
            "CREATE ROLE marketplace_app WITH LOGIN NOSUPERUSER NOCREATEDB "
            "NOCREATEROLE NOREPLICATION NOBYPASSRLS "
            f"PASSWORD '{app_password}';"
        )
        missing_role = "marketplace_migrator"
        existing_password = app_password
    else:
        create_role = (
            "CREATE ROLE marketplace_migrator WITH LOGIN NOSUPERUSER NOCREATEDB "
            "NOCREATEROLE NOREPLICATION NOBYPASSRLS "
            f"PASSWORD '{migration_password}';"
        )
        missing_role = "marketplace_app"
        existing_password = migration_password
    _local_sql(
        container,
        create_role
        + "CREATE TABLE public.kept (note text); INSERT INTO public.kept VALUES ('kept-row');",
        hidden,
    )
    assert _public_database_privileges(container, hidden) == "true false true"
    _assert_boundary(container, hidden, "ok", "--preflight")
    _local_sql(container, "GRANT CREATE ON DATABASE marketplace TO PUBLIC;", hidden)
    assert _public_database_privileges(container, hidden) == "true true true"
    _assert_boundary(container, hidden, "database-create", "--preflight")
    before = _catalog_snapshot(container, hidden)
    denied = _provision(container, migration_password, hidden)
    assert denied.returncode != 0
    details = _redact(denied.stderr, hidden)
    assert "database-create" in details
    assert "Nothing was revoked." in details
    assert _catalog_snapshot(container, hidden) == before
    assert _local_sql(
        container,
        f"SELECT count(*) FROM pg_roles WHERE rolname = '{missing_role}';",
        hidden,
    ) == "0"
    assert _local_sql(
        container,
        "SELECT count(*) FROM pg_namespace WHERE nspname = 'marketplace';",
        hidden,
    ) == "0"
    _assert_login(network, existing_role, existing_password, hidden)
    repeated = _provision(container, migration_password, hidden)
    assert repeated.returncode != 0
    assert "database-create" in _redact(repeated.stderr, hidden)
    assert _catalog_snapshot(container, hidden) == before
    _local_sql(container, "REVOKE CREATE ON DATABASE marketplace FROM PUBLIC;", hidden)
    assert _public_database_privileges(container, hidden) == "true false true"
    accepted = _provision(container, migration_password, hidden)
    assert accepted.returncode == 0, _redact(accepted.stderr, hidden)
    assert _local_sql(container, "SELECT note FROM public.kept;", hidden) == "kept-row"
    assert _public_database_privileges(container, hidden) == "true false true"
    _assert_login(network, "marketplace_app", app_password, hidden)
    _assert_login(network, "marketplace_migrator", migration_password, hidden)
    assert _local_sql(
        container,
        """
        SELECT owner_role.rolname
        FROM pg_namespace namespace
        JOIN pg_roles owner_role ON owner_role.oid = namespace.nspowner
        WHERE namespace.nspname = 'marketplace';
        """,
        hidden,
    ) == "marketplace_migrator"
    _assert_boundary(container, hidden, "ok")
