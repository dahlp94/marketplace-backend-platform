"""Opt-in PostgreSQL checks. Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run them.

Disposable resources use the marketplace-dbtest- prefix and are removed afterward.
"""

import base64
import os
import re
import secrets
import socket
import subprocess
import time
import uuid
from pathlib import Path

import pytest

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
VALIDATOR = REPO / "docker" / "postgres" / "validate-app-role.sh"
PROBE = REPO / "tests" / "integration" / "probe_runtime.py"
IMAGE = "marketplace-backend-platform:local"
POSTGRES_IMAGE = "postgres:18.7-trixie"
SPECIAL_PASSWORD = " p@ss w'ord:/?#[]% "
_OWNED: list[tuple[str, str]] = []


def _owned(kind: str, name: str) -> str:
    checked = name.split("|", 1)[-1] if kind == "compose" else name
    if not checked.startswith("marketplace-dbtest-"):
        raise RuntimeError(f"refusing to track an unrelated Docker name: {name}")
    _OWNED.append((kind, name))
    return name


def _generated_test_password() -> str:
    """Return a generated integration-test password, not an operator credential."""
    return secrets.token_hex(16)


def _credential_forms(secrets_to_hide: list[str]) -> list[str]:
    forms: list[str] = []
    seen: set[str] = set()
    for secret in secrets_to_hide:
        if not secret or secret in seen:
            continue
        seen.add(secret)
        forms.append(secret)
        encoded = base64.b64encode(secret.encode()).decode()
        if encoded not in seen:
            seen.add(encoded)
            forms.append(encoded)
    return forms


def _redact(text: str, secrets_to_hide: list[str]) -> str:
    redacted = text
    for secret in _credential_forms(secrets_to_hide):
        redacted = redacted.replace(secret, "[redacted]")
    return redacted


def _assert_hidden(text: str, secrets_to_hide: list[str]) -> None:
    for secret in _credential_forms(secrets_to_hide):
        assert secret not in text


def _run(
    args: list[str],
    *,
    secrets_to_hide: list[str],
    disposable_credentials: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: int = 180,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    result = _output(
        args,
        secrets_to_hide=secrets_to_hide,
        disposable_credentials=disposable_credentials,
        input_text=input_text,
        timeout=timeout,
        cwd=cwd,
    )
    if result.returncode != 0:
        details = _redact(f"{result.stdout}\n{result.stderr}", secrets_to_hide)
        raise AssertionError(details[-4000:])
    return result


def _output(
    args: list[str],
    *,
    secrets_to_hide: list[str],
    disposable_credentials: dict[str, str] | None = None,
    input_text: str | None = None,
    timeout: int = 180,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command. Disposable test credentials are inherited, not placed in argv."""
    env = None
    if disposable_credentials is not None:
        env = os.environ.copy()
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
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    project,
                    "--env-file",
                    env_file,
                    "down",
                    "-v",
                    "--remove-orphans",
                ],
                cwd=REPO,
                capture_output=True,
                check=False,
            )
            Path(env_file).unlink(missing_ok=True)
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


def _token(prefix: str) -> str:
    return _owned(prefix, f"marketplace-dbtest-{prefix}-{uuid.uuid4().hex[:10]}")


def _wait_ready(container: str, user: str, database: str, secrets_to_hide: list[str]) -> None:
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
                user,
                "-d",
                database,
            ],
            secrets_to_hide=secrets_to_hide,
        )
        if result.returncode == 0:
            return
        time.sleep(1)
    logs = _output(["docker", "logs", container], secrets_to_hide=secrets_to_hide)
    raise AssertionError(
        _redact(f"{logs.stdout}\n{logs.stderr}", secrets_to_hide)[-4000:]
    )


def _wait_exit(container: str, secrets_to_hide: list[str]) -> int:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = _output(
            ["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", container],
            secrets_to_hide=secrets_to_hide,
        )
        status, code = result.stdout.split()
        if status == "exited":
            return int(code)
        time.sleep(1)
    logs = _output(["docker", "logs", container], secrets_to_hide=secrets_to_hide)
    raise AssertionError(_redact(logs.stderr, secrets_to_hide)[-4000:])


def _start_postgres(
    *,
    network: str,
    admin_password: str,
    app_password: str,
    init_path: str | None,
    manual_script: bool,
    database: str = "marketplace",
    admin_user: str = "marketplace_admin",
) -> str:
    volume = _token("volume")
    container = _token("container")
    hidden = [admin_password, app_password]
    disposable = {
        "POSTGRES_PASSWORD": admin_password,
        "APP_DB_PASSWORD": app_password,
    }
    _run(
        ["docker", "volume", "create", "--label", "marketplace-db-test=1", volume],
        secrets_to_hide=hidden,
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
        f"POSTGRES_DB={database}",
        "-e",
        f"POSTGRES_USER={admin_user}",
        "-e",
        "POSTGRES_PASSWORD",
        "-e",
        "APP_DB_PASSWORD",
        "-v",
        f"{volume}:/var/lib/postgresql",
    ]
    if init_path is not None:
        args.extend(
            [
                "-v",
                f"{init_path}:/docker-entrypoint-initdb.d/01-create-app-role.sh:ro",
            ]
        )
    if init_path is not None or manual_script:
        args.extend(["-v", f"{VALIDATOR}:/usr/local/bin/validate-app-role.sh:ro"])
        args.extend(["-v", f"{PASSWORD_LIB}:/usr/local/bin/migration-password-file.sh:ro"])
    if manual_script:
        args.extend(["-v", f"{SCRIPT}:/opt/provision-app-role.sh:ro"])
    args.append(POSTGRES_IMAGE)
    _run(args, secrets_to_hide=hidden, disposable_credentials=disposable)
    return container


def _network() -> str:
    name = _token("network")
    _run(
        ["docker", "network", "create", "--label", "marketplace-db-test=1", name],
        secrets_to_hide=[],
    )
    return name


def _local_sql(container: str, user: str, database: str, sql: str, secrets_to_hide: list[str]) -> str:
    result = _run(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-U",
            user,
            "-d",
            database,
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
    database: str,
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
            database,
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


def _probe(
    network: str,
    image: str,
    command: str,
    env_pairs: list[tuple[str, str]],
    secrets_to_hide: list[str],
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    args = [
        "docker",
        "run",
        "--rm",
        "--network",
        network,
        "--entrypoint",
        "python",
        "-v",
        f"{PROBE}:/opt/probe_runtime.py:ro",
    ]
    disposable = {key: value for key, value in env_pairs}
    for key in disposable:
        args.extend(["-e", key])
    args.extend([image, "/opt/probe_runtime.py", command])
    return _output(
        args,
        secrets_to_hide=secrets_to_hide,
        disposable_credentials=disposable,
        timeout=timeout,
    )


def _define_app_role(
    container: str,
    password: str,
    attributes: str,
    secrets_to_hide: list[str],
) -> None:
    """Create marketplace_app. The password is inherited by psql, not passed in argv."""
    if re.fullmatch(r"[A-Z ]+", attributes) is None:
        raise AssertionError("role attributes must be a fixed SQL keyword list")
    _run(
        [
            "docker",
            "exec",
            "-i",
            "-e",
            "DISPOSABLE_ROLE_PASSWORD",
            container,
            "psql",
            "-U",
            "marketplace_admin",
            "-d",
            "marketplace",
            "-w",
            "-X",
            "-q",
            "-t",
            "-A",
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input_text=(
            "\\getenv role_password DISPOSABLE_ROLE_PASSWORD\n"
            "SELECT format(\n"
            f"  'CREATE ROLE marketplace_app WITH {attributes} PASSWORD %L',\n"
            "  :'role_password'\n"
            ")\n"
            "\\gexec\n"
        ),
        secrets_to_hide=secrets_to_hide,
        disposable_credentials={"DISPOSABLE_ROLE_PASSWORD": password},
    )


def _set_stored_password(
    container: str,
    password: str,
    secrets_to_hide: list[str],
) -> None:
    """Change the stored role password without a SQL literal in the client arguments."""
    _run(
        [
            "docker",
            "exec",
            "-i",
            "-e",
            "DISPOSABLE_ROLE_PASSWORD",
            container,
            "psql",
            "-U",
            "marketplace_admin",
            "-d",
            "marketplace",
            "-w",
            "-X",
            "-q",
            "-t",
            "-A",
            "-v",
            "ON_ERROR_STOP=1",
        ],
        input_text=(
            "\\getenv role_password DISPOSABLE_ROLE_PASSWORD\n"
            "SELECT format('ALTER ROLE marketplace_app PASSWORD %L', :'role_password')\n"
            "\\gexec\n"
        ),
        secrets_to_hide=secrets_to_hide,
        disposable_credentials={"DISPOSABLE_ROLE_PASSWORD": password},
    )


def _app_env(password: str, database: str = "marketplace") -> list[tuple[str, str]]:
    return [
        ("MARKETPLACE_DB_HOST", "db"),
        ("MARKETPLACE_DB_PORT", "5432"),
        ("MARKETPLACE_DB_NAME", database),
        ("MARKETPLACE_DB_USER", "marketplace_app"),
        ("MARKETPLACE_DB_PASSWORD", password),
    ]


def test_image_is_non_root_and_uses_the_binary_driver(api_image: str) -> None:
    identity = _run(
        ["docker", "run", "--rm", "--entrypoint", "id", api_image],
        secrets_to_hide=[],
    )
    assert "uid=10001(marketplace)" in identity.stdout
    assert "gid=10001(marketplace)" in identity.stdout

    versions = _run(
        [
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "python",
            api_image,
            "-c",
            (
                "import psycopg, psycopg.pq as pq, sys;"
                "from importlib.metadata import version;"
                "import marketplace;"
                "print(sys.version.split()[0]);"
                "print(psycopg.__version__);"
                "print(pq.__impl__);"
                "print(version('marketplace-backend-platform'));"
                "print(marketplace.__file__)"
            ),
        ],
        secrets_to_hide=[],
    )
    lines = versions.stdout.splitlines()
    assert lines[0].startswith("3.13.")
    assert lines[1] == "3.3.10"
    assert lines[2] == "binary"
    assert lines[3] == "0.1.0"
    assert "site-packages" in lines[4]


def test_fresh_cluster_authentication_transactions_and_pool(api_image: str) -> None:
    admin_password = secrets.token_hex(16)
    app_password = secrets.token_hex(16)
    wrong_password = secrets.token_hex(16)
    hidden = [admin_password, app_password, wrong_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        init_path=str(SCRIPT),
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    mounts = _run(
        ["docker", "inspect", "-f", "{{range .Mounts}}{{.Destination}} {{.RW}} {{end}}", container],
        secrets_to_hide=hidden,
    )
    assert "/docker-entrypoint-initdb.d/01-create-app-role.sh false" in mounts.stdout
    assert "/usr/local/bin/validate-app-role.sh false" in mounts.stdout
    assert "/usr/local/bin/migration-password-file.sh false" in mounts.stdout

    logged_in = _network_sql(
        network,
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT current_user || ' ' || current_database()",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)
    assert logged_in.stdout.strip() == "marketplace_app marketplace"

    rejected = _network_sql(
        network,
        "marketplace_app",
        wrong_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    assert rejected.returncode != 0
    assert "password authentication failed" in rejected.stderr
    assert app_password not in rejected.stderr
    assert wrong_password not in rejected.stderr

    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        """
        CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);
        INSERT INTO preserved_marker (id, note) VALUES (1, 'kept');
        CREATE TABLE integration_probe (id integer PRIMARY KEY, note text NOT NULL);
        GRANT SELECT, INSERT, DELETE ON integration_probe TO marketplace_app;
        """,
        hidden,
    )
    env = _app_env(app_password) + [
        ("PROBE_ADMIN_USER", "marketplace_admin"),
        ("PROBE_ADMIN_PASSWORD", admin_password),
    ]
    probed = _probe(network, api_image, "all", env, hidden, timeout=90)
    assert probed.returncode == 0, _redact(probed.stdout + probed.stderr, hidden)
    assert "RESULT identity ok" in probed.stdout
    assert "RESULT transactions ok" in probed.stdout
    assert "RESULT pool ok" in probed.stdout
    assert "RESULT impl binary" in probed.stdout
    _assert_hidden(probed.stdout + probed.stderr, hidden)

    rerun = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    assert rerun.returncode == 0, _redact(rerun.stdout + rerun.stderr, hidden)
    _assert_hidden(rerun.stdout + rerun.stderr, hidden)
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT note FROM preserved_marker WHERE id = 1",
            hidden,
        )
        == "kept"
    )
    still_there = _network_sql(
        network,
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT note FROM integration_probe WHERE id = 1",
        hidden,
    )
    assert still_there.returncode == 0
    assert still_there.stdout.strip() == "committed"


def test_special_character_password_authenticates_over_tcp(api_image: str) -> None:
    admin_password = secrets.token_hex(16)
    hidden = [admin_password, SPECIAL_PASSWORD, "wrong-password"]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=SPECIAL_PASSWORD,
        init_path=str(SCRIPT),
        manual_script=False,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    probed = _probe(
        network,
        api_image,
        "identity",
        _app_env(SPECIAL_PASSWORD),
        hidden,
    )
    assert probed.returncode == 0, _redact(probed.stdout + probed.stderr, hidden)
    assert "RESULT identity ok" in probed.stdout
    _assert_hidden(probed.stdout + probed.stderr, hidden)
    rejected = _probe(
        network,
        api_image,
        "reject",
        _app_env("wrong-password"),
        hidden,
    )
    assert rejected.returncode == 0, _redact(rejected.stdout + rejected.stderr, hidden)
    assert "RESULT authentication-rejected" in rejected.stdout
    _assert_hidden(rejected.stdout + rejected.stderr, hidden)


def test_existing_cluster_provisioning_preserves_data() -> None:
    admin_password = secrets.token_hex(16)
    app_password = secrets.token_hex(16)
    hidden = [admin_password, app_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        init_path=None,
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        "CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);"
        "INSERT INTO preserved_marker (id, note) VALUES (7, 'preexisting');",
        hidden,
    )
    provision = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    assert provision.returncode == 0, _redact(provision.stdout + provision.stderr, hidden)
    _assert_hidden(provision.stdout + provision.stderr, hidden)
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT note FROM preserved_marker WHERE id = 7",
            hidden,
        )
        == "preexisting"
    )
    logged_in = _network_sql(
        network,
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT current_user",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)
    assert logged_in.stdout.strip() == "marketplace_app"


def test_conflicting_role_is_left_unchanged() -> None:
    admin_password = secrets.token_hex(16)
    original_password = secrets.token_hex(16)
    attempted_password = secrets.token_hex(16)
    hidden = [admin_password, original_password, attempted_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=attempted_password,
        init_path=None,
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        "CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);"
        "INSERT INTO preserved_marker (id, note) VALUES (1, 'kept');",
        hidden,
    )
    _define_app_role(
        container,
        original_password,
        "LOGIN SUPERUSER",
        hidden,
    )
    provision = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    assert provision.returncode != 0
    message = provision.stdout + provision.stderr
    assert "do not match the application login" in message
    assert "Existing data is left in place." in message
    assert "down -v" not in message
    _assert_hidden(message, hidden)
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT rolsuper FROM pg_roles WHERE rolname = 'marketplace_app'",
            hidden,
        )
        == "t"
    )
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT note FROM preserved_marker WHERE id = 1",
            hidden,
        )
        == "kept"
    )
    logged_in = _network_sql(
        network,
        "marketplace_app",
        original_password,
        "marketplace",
        "SELECT current_user",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)


def test_credential_mismatch_does_not_rotate_password() -> None:
    admin_password = secrets.token_hex(16)
    original_password = secrets.token_hex(16)
    attempted_password = secrets.token_hex(16)
    hidden = [admin_password, original_password, attempted_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=attempted_password,
        init_path=None,
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        "CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);"
        "INSERT INTO preserved_marker (id, note) VALUES (1, 'kept');",
        hidden,
    )
    _define_app_role(
        container,
        original_password,
        "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
        hidden,
    )
    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        "GRANT CONNECT ON DATABASE marketplace TO marketplace_app;",
        hidden,
    )
    provision = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    assert provision.returncode != 0
    message = provision.stdout + provision.stderr
    assert "Password authentication for marketplace_app failed." in message
    assert "stored password was not changed" in message
    assert "Existing data is left in place." in message
    _assert_hidden(message, hidden)
    original = _network_sql(
        network,
        "marketplace_app",
        original_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    attempted = _network_sql(
        network,
        "marketplace_app",
        attempted_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    assert original.returncode == 0, _redact(original.stderr, hidden)
    assert attempted.returncode != 0
    assert "password authentication failed" in attempted.stderr
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT note FROM preserved_marker WHERE id = 1",
            hidden,
        )
        == "kept"
    )


def test_unsafe_bootstrap_inputs_fail_without_asking_to_delete_data() -> None:
    admin_password = secrets.token_hex(16)
    app_password = secrets.token_hex(16)
    hidden = [admin_password, app_password]
    empty_password = _start_postgres(
        network=_network(),
        admin_password=admin_password,
        app_password="",
        init_path=str(SCRIPT),
        manual_script=False,
    )
    empty_code = _wait_exit(empty_password, hidden)
    empty_logs = _output(["docker", "logs", empty_password], secrets_to_hide=hidden)
    empty_text = empty_logs.stdout + empty_logs.stderr
    assert empty_code != 0
    assert "APP_DB_PASSWORD is unset or empty." in empty_text
    assert "down -v" not in empty_text
    _assert_hidden(empty_text, hidden)

    conflict = _start_postgres(
        network=_network(),
        admin_password=admin_password,
        app_password=app_password,
        init_path=str(SCRIPT),
        manual_script=False,
        admin_user="marketplace_app",
    )
    conflict_code = _wait_exit(conflict, hidden)
    conflict_logs = _output(["docker", "logs", conflict], secrets_to_hide=hidden)
    conflict_text = conflict_logs.stdout + conflict_logs.stderr
    assert conflict_code != 0
    assert "must be distinct" in conflict_text
    assert "down -v" not in conflict_text
    _assert_hidden(conflict_text, hidden)


def test_api_serves_info_when_postgresql_is_unavailable(api_image: str) -> None:
    network = _network()
    wrong_password = secrets.token_hex(16)
    hidden = [wrong_password]
    container = _token("container")
    _run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            container,
            "--network",
            network,
            "--network-alias",
            "api",
            "-e",
            "MARKETPLACE_ENVIRONMENT=production",
            "-e",
            "MARKETPLACE_DEBUG=false",
            "-e",
            "MARKETPLACE_DB_HOST=db",
            "-e",
            "MARKETPLACE_DB_PORT=5432",
            "-e",
            "MARKETPLACE_DB_NAME=marketplace",
            "-e",
            "MARKETPLACE_DB_USER=marketplace_app",
            "-e",
            "MARKETPLACE_DB_PASSWORD",
            api_image,
        ],
        secrets_to_hide=hidden,
        disposable_credentials={"MARKETPLACE_DB_PASSWORD": wrong_password},
    )
    deadline = time.monotonic() + 30
    body = ""
    while time.monotonic() < deadline:
        result = _output(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                network,
                "--entrypoint",
                "python",
                api_image,
                "-c",
                "import urllib.request; print(urllib.request.urlopen('http://api:8000/api/v1/info', timeout=3).read().decode())",
            ],
            secrets_to_hide=hidden,
            timeout=20,
        )
        if result.returncode == 0:
            body = result.stdout.strip()
            break
        time.sleep(1)
    assert body == '{"service":"marketplace-backend-platform","api_version":"v1"}'
    logs = _output(["docker", "logs", container], secrets_to_hide=hidden)
    assert wrong_password not in logs.stdout + logs.stderr
    _run(["docker", "stop", "-t", "15", container], secrets_to_hide=hidden, timeout=30)
    stopped = _run(
        ["docker", "inspect", "-f", "{{.State.ExitCode}}", container],
        secrets_to_hide=hidden,
    )
    assert stopped.stdout.strip() == "0"

    invalid = _output(
        [
            "docker",
            "run",
            "--rm",
            "-e",
            "MARKETPLACE_ENVIRONMENT=production",
            "-e",
            "MARKETPLACE_DEBUG=false",
            api_image,
        ],
        secrets_to_hide=[],
    )
    assert invalid.returncode != 0
    assert "production requires complete database configuration" in invalid.stderr


def test_compose_initializes_the_application_role(tmp_path, api_image: str) -> None:
    project = f"marketplace-dbtest-{uuid.uuid4().hex[:10]}"
    admin_password = secrets.token_hex(16)
    app_password = secrets.token_hex(16)
    hidden = [admin_password, app_password]
    env_file = tmp_path / "compose.env"
    env_file.write_text(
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
    os.chmod(env_file, 0o600)
    _owned("compose", f"{env_file}|{project}")
    config = _output(
        [
            "docker",
            "compose",
            "-p",
            project,
            "--env-file",
            str(env_file),
            "config",
            "--format",
            "json",
        ],
        secrets_to_hide=hidden,
        cwd=REPO,
    )
    assert config.returncode == 0, _redact(config.stderr, hidden)
    import json

    document = json.loads(config.stdout)
    assert set(document["services"]) == {"api", "db"}

    def env_map(value: object) -> dict[str, str]:
        if isinstance(value, dict):
            return {str(key): str(item) for key, item in value.items()}
        mapping: dict[str, str] = {}
        for item in value:  # type: ignore[union-attr]
            key, separator, item_value = str(item).partition("=")
            if separator:
                mapping[key] = item_value
        return mapping

    api_env = env_map(document["services"]["api"]["environment"])
    db_env = env_map(document["services"]["db"]["environment"])
    if api_env.get("MARKETPLACE_DB_PASSWORD") != app_password:
        raise AssertionError("MARKETPLACE_DB_PASSWORD was not taken from APP_DB_PASSWORD")
    if db_env.get("APP_DB_PASSWORD") != app_password:
        raise AssertionError("APP_DB_PASSWORD was not passed to the database service")
    assert api_env["MARKETPLACE_DB_HOST"] == "db"
    assert str(api_env["MARKETPLACE_DB_PORT"]) == "5432"
    assert api_env["MARKETPLACE_DB_NAME"] == "marketplace"
    assert api_env["MARKETPLACE_DB_USER"] == "marketplace_app"
    assert "POSTGRES_PASSWORD" not in api_env
    assert db_env["POSTGRES_USER"] == "marketplace_admin"
    published = document["services"]["db"].get("ports")
    assert not published
    assert document["services"]["api"]["ports"][0]["host_ip"] == "127.0.0.1"
    assert document["services"]["api"]["depends_on"]["db"]["condition"] == "service_healthy"
    healthcheck = document["services"]["db"]["healthcheck"]["test"]
    rendered_healthcheck = " ".join(healthcheck) if isinstance(healthcheck, list) else str(healthcheck)
    assert "pg_isready" in rendered_healthcheck
    assert "validate-app-role.sh --require" in rendered_healthcheck
    _run(
        [
            "docker",
            "compose",
            "-p",
            project,
            "--env-file",
            str(env_file),
            "up",
            "-d",
            "db",
        ],
        secrets_to_hide=hidden,
        cwd=REPO,
        timeout=180,
    )
    db_id = _run(
        [
            "docker",
            "compose",
            "-p",
            project,
            "--env-file",
            str(env_file),
            "ps",
            "-q",
            "db",
        ],
        secrets_to_hide=hidden,
        cwd=REPO,
    ).stdout.strip()
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        health = _output(
            ["docker", "inspect", "-f", "{{.State.Health.Status}}", db_id],
            secrets_to_hide=hidden,
        )
        if health.stdout.strip() == "healthy":
            break
        time.sleep(1)
    else:
        logs = _output(["docker", "logs", db_id], secrets_to_hide=hidden)
        raise AssertionError(_redact(logs.stderr, hidden)[-4000:])
    network = f"{project}_default"
    logged_in = _network_sql(
        network,
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT current_user || ' ' || current_database()",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)
    assert logged_in.stdout.strip() == "marketplace_app marketplace"


_COMPATIBLE_ATTRIBUTES = (
    "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
)
_MEMBERSHIPS_SQL = """
SELECT coalesce(string_agg(granted.rolname, ',' ORDER BY granted.rolname), '')
FROM pg_auth_members membership
JOIN pg_roles member ON member.oid = membership.member
JOIN pg_roles granted ON granted.oid = membership.roleid
WHERE member.rolname = 'marketplace_app'
"""


def _memberships(container: str, secrets_to_hide: list[str]) -> str:
    return _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        _MEMBERSHIPS_SQL,
        secrets_to_hide,
    )


def _marker(container: str, secrets_to_hide: list[str]) -> str:
    return _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        "SELECT note FROM preserved_marker WHERE id = 1",
        secrets_to_hide,
    )


def _install_app_role(
    container: str,
    password: str,
    grant_sql: str,
    secrets_to_hide: list[str],
) -> None:
    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        "CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);"
        "INSERT INTO preserved_marker (id, note) VALUES (1, 'kept');",
        secrets_to_hide,
    )
    _define_app_role(container, password, _COMPATIBLE_ATTRIBUTES, secrets_to_hide)
    _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        grant_sql,
        secrets_to_hide,
    )


def _assert_container_env(
    container: str,
    name: str,
    expected: str,
    secrets_to_hide: list[str],
) -> None:
    if re.fullmatch(r"[A-Z_][A-Z0-9_]*", name) is None:
        raise AssertionError("unexpected environment variable name")
    result = _output(
        [
            "docker",
            "exec",
            "-e",
            "DISPOSABLE_EXPECTED",
            container,
            "sh",
            "-c",
            f'test "${name}" = "$DISPOSABLE_EXPECTED"',
        ],
        secrets_to_hide=secrets_to_hide,
        disposable_credentials={"DISPOSABLE_EXPECTED": expected},
    )
    assert result.returncode == 0, _redact(result.stdout + result.stderr, secrets_to_hide)


def _scrubbed_compose_env() -> dict[str, str]:
    """Keep operator database credentials out of Compose interpolation."""
    env = os.environ.copy()
    for name in (
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "APP_DB_PASSWORD",
        "MARKETPLACE_DB_PASSWORD",
    ):
        env.pop(name, None)
    return env


def _compose_command(
    project: str,
    env_file: Path,
    args: list[str],
    override: Path | None,
) -> list[str]:
    command = [
        "docker",
        "compose",
        "-p",
        project,
        "--env-file",
        str(env_file),
        "-f",
        str(REPO / "compose.yaml"),
    ]
    if override is not None:
        command.extend(["-f", str(override)])
    command.extend(args)
    return command


def _compose(
    project: str,
    env_file: Path,
    args: list[str],
    secrets_to_hide: list[str],
    override: Path | None = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    result = _compose_output(project, env_file, args, secrets_to_hide, override, timeout)
    if result.returncode != 0:
        raise AssertionError(
            _redact(f"{result.stdout}\n{result.stderr}", secrets_to_hide)[-4000:]
        )
    return result


def _compose_output(
    project: str,
    env_file: Path,
    args: list[str],
    secrets_to_hide: list[str],
    override: Path | None = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    del secrets_to_hide
    return subprocess.run(
        _compose_command(project, env_file, args, override),
        text=True,
        capture_output=True,
        timeout=timeout,
        cwd=REPO,
        env=_scrubbed_compose_env(),
        check=False,
    )


def _write_compose_env(directory: Path, admin_password: str, app_password: str) -> Path:
    env_file = directory / "compose.env"
    env_file.write_text(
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
    os.chmod(env_file, 0o600)
    return env_file


def _loopback_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _write_override(
    directory: Path,
    *,
    volume_name: str | None = None,
    api_port: int | None = None,
) -> Path:
    lines = ["services:"]
    if volume_name is not None:
        lines.extend(
            [
                "  db:",
                "    volumes:",
                "      - seeded:/var/lib/postgresql",
            ]
        )
    if api_port is not None:
        lines.extend(
            [
                "  api:",
                "    image: marketplace-backend-platform:local",
                "    pull_policy: never",
                "    ports: !override",
                f'      - "127.0.0.1:{api_port}:8000"',
            ]
        )
    if volume_name is not None:
        lines.extend(
            [
                "volumes:",
                "  seeded:",
                "    external: true",
                f"    name: {volume_name}",
            ]
        )
    override = directory / "compose.override.yml"
    override.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return override


def _health(container_id: str, secrets_to_hide: list[str]) -> str:
    result = _output(
        [
            "docker",
            "inspect",
            "-f",
            "{{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}",
            container_id,
        ],
        secrets_to_hide=secrets_to_hide,
    )
    return result.stdout.strip()


def _wait_health(
    container_id: str,
    expected: str,
    secrets_to_hide: list[str],
    timeout: int = 90,
) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        last = _health(container_id, secrets_to_hide)
        if last == expected:
            return
        time.sleep(1)
    logs = _output(["docker", "logs", container_id], secrets_to_hide=secrets_to_hide)
    raise AssertionError(
        f"health stayed {last}; expected {expected}\n"
        + _redact(f"{logs.stdout}\n{logs.stderr}", secrets_to_hide)[-2000:]
    )


def _seed_volume(
    admin_password: str,
    app_password: str,
    secrets_to_hide: list[str],
    setup,
) -> str:
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        init_path=None,
        manual_script=False,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", secrets_to_hide)
    setup(container)
    volume = _run(
        [
            "docker",
            "inspect",
            "-f",
            '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql"}}{{.Name}}{{end}}{{end}}',
            container,
        ],
        secrets_to_hide=secrets_to_hide,
    ).stdout.strip()
    assert volume.startswith("marketplace-dbtest-")
    _run(["docker", "stop", "-t", "20", container], secrets_to_hide=secrets_to_hide, timeout=40)
    return volume


def _service_id(
    project: str,
    env_file: Path,
    service: str,
    secrets_to_hide: list[str],
    override: Path | None = None,
) -> str:
    return _compose(
        project,
        env_file,
        ["ps", "-q", service],
        secrets_to_hide,
        override,
    ).stdout.strip()


def test_direct_privileged_membership_is_left_unchanged() -> None:
    admin_password = _generated_test_password()
    original_password = _generated_test_password()
    attempted_password = _generated_test_password()
    hidden = [admin_password, original_password, attempted_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=attempted_password,
        init_path=None,
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    _install_app_role(
        container,
        original_password,
        "GRANT pg_monitor TO marketplace_app;",
        hidden,
    )
    before = _memberships(container, hidden)
    assert before == "pg_monitor"
    provision = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    message = provision.stdout + provision.stderr
    assert provision.returncode != 0
    assert "do not match the application login" in message
    assert "Existing data is left in place." in message
    _assert_hidden(message, hidden)
    assert _memberships(container, hidden) == before
    assert _marker(container, hidden) == "kept"
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT rolsuper FROM pg_roles WHERE rolname = 'marketplace_app'",
            hidden,
        )
        == "f"
    )
    logged_in = _network_sql(
        network,
        "marketplace_app",
        original_password,
        "marketplace",
        "SELECT current_user",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)


def test_indirect_privileged_membership_is_left_unchanged() -> None:
    admin_password = _generated_test_password()
    original_password = _generated_test_password()
    attempted_password = _generated_test_password()
    hidden = [admin_password, original_password, attempted_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=attempted_password,
        init_path=None,
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    _install_app_role(
        container,
        original_password,
        "CREATE ROLE intermediate_priv NOLOGIN;"
        "GRANT pg_read_all_data TO intermediate_priv;"
        "GRANT intermediate_priv TO marketplace_app;",
        hidden,
    )
    assert _memberships(container, hidden) == "intermediate_priv"
    inherited = _local_sql(
        container,
        "marketplace_admin",
        "marketplace",
        """
        SELECT coalesce(string_agg(granted.rolname, ',' ORDER BY granted.rolname), '')
        FROM pg_auth_members membership
        JOIN pg_roles member ON member.oid = membership.member
        JOIN pg_roles granted ON granted.oid = membership.roleid
        WHERE member.rolname = 'intermediate_priv'
        """,
        hidden,
    )
    assert inherited == "pg_read_all_data"
    assert (
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "SELECT rolsuper::int::text || rolcreatedb::int::text || rolcreaterole::int::text "
            "|| rolreplication::int::text || rolbypassrls::int::text "
            "FROM pg_roles WHERE rolname = 'marketplace_app'",
            hidden,
        )
        == "00000"
    )
    provision = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    message = provision.stdout + provision.stderr
    assert provision.returncode != 0
    assert "memberships" in message
    assert "Existing data is left in place." in message
    _assert_hidden(message, hidden)
    assert _memberships(container, hidden) == "intermediate_priv"
    assert _marker(container, hidden) == "kept"
    logged_in = _network_sql(
        network,
        "marketplace_app",
        original_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)


def test_existing_compatible_role_without_memberships_is_reused() -> None:
    admin_password = _generated_test_password()
    app_password = _generated_test_password()
    wrong_password = _generated_test_password()
    hidden = [admin_password, app_password, wrong_password]
    network = _network()
    container = _start_postgres(
        network=network,
        admin_password=admin_password,
        app_password=app_password,
        init_path=None,
        manual_script=True,
    )
    _wait_ready(container, "marketplace_admin", "marketplace", hidden)
    _install_app_role(
        container,
        app_password,
        "GRANT CONNECT ON DATABASE marketplace TO marketplace_app;",
        hidden,
    )
    assert _memberships(container, hidden) == ""
    provision = _output(
        ["docker", "exec", container, "/opt/provision-app-role.sh"],
        secrets_to_hide=hidden,
    )
    assert provision.returncode == 0, _redact(provision.stdout + provision.stderr, hidden)
    _assert_hidden(provision.stdout + provision.stderr, hidden)
    assert _memberships(container, hidden) == ""
    assert _marker(container, hidden) == "kept"
    logged_in = _network_sql(
        network,
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT current_user",
        hidden,
    )
    rejected = _network_sql(
        network,
        "marketplace_app",
        wrong_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)
    assert logged_in.stdout.strip() == "marketplace_app"
    assert rejected.returncode != 0
    _assert_hidden(rejected.stderr, hidden)


def test_conflicting_existing_role_blocks_compose_startup(tmp_path, api_image: str) -> None:
    assert api_image == IMAGE
    admin_password = _generated_test_password()
    original_password = _generated_test_password()
    app_password = _generated_test_password()
    hidden = [admin_password, original_password, app_password]
    volume = _seed_volume(
        admin_password,
        app_password,
        hidden,
        lambda container: _install_app_role(
            container,
            original_password,
            "GRANT pg_monitor TO marketplace_app;",
            hidden,
        ),
    )
    project = f"marketplace-dbtest-{uuid.uuid4().hex[:10]}"
    env_file = _write_compose_env(tmp_path, admin_password, app_password)
    override = _write_override(tmp_path, volume_name=volume, api_port=_loopback_port())
    _owned("compose", f"{env_file}|{project}")
    _compose(project, env_file, ["up", "-d", "--no-build", "db"], hidden, override, timeout=180)
    db_id = _service_id(project, env_file, "db", hidden, override)
    _wait_health(db_id, "unhealthy", hidden, timeout=90)
    ready = _output(
        [
            "docker",
            "exec",
            db_id,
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
        secrets_to_hide=hidden,
    )
    assert ready.returncode == 0
    assert _health(db_id, hidden) == "unhealthy"
    try:
        started = _compose_output(
            project,
            env_file,
            ["up", "-d", "--no-build", "--wait", "--wait-timeout", "20", "api"],
            hidden,
            override,
            timeout=40,
        )
    except subprocess.TimeoutExpired:
        started = None
    if started is not None and started.returncode == 0:
        raise AssertionError(_redact(started.stdout + started.stderr, hidden)[-2000:])
    running = _compose_output(
        project,
        env_file,
        ["ps", "--status", "running", "-q", "api"],
        hidden,
        override,
    )
    assert running.stdout.strip() == ""
    provision = _output(
        ["docker", "exec", db_id, "/docker-entrypoint-initdb.d/01-create-app-role.sh"],
        secrets_to_hide=hidden,
    )
    message = provision.stdout + provision.stderr
    assert provision.returncode != 0
    assert "do not match the application login" in message
    _assert_hidden(message, hidden)
    assert _memberships(db_id, hidden) == "pg_monitor"
    assert _marker(db_id, hidden) == "kept"


def test_existing_volume_can_be_provisioned_while_unhealthy(tmp_path) -> None:
    admin_password = _generated_test_password()
    app_password = _generated_test_password()
    hidden = [admin_password, app_password]

    def setup(container: str) -> None:
        _local_sql(
            container,
            "marketplace_admin",
            "marketplace",
            "CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);"
            "INSERT INTO preserved_marker (id, note) VALUES (1, 'kept');",
            hidden,
        )

    volume = _seed_volume(admin_password, app_password, hidden, setup)
    project = f"marketplace-dbtest-{uuid.uuid4().hex[:10]}"
    env_file = _write_compose_env(tmp_path, admin_password, app_password)
    override = _write_override(tmp_path, volume_name=volume)
    _owned("compose", f"{env_file}|{project}")
    _compose(project, env_file, ["up", "-d", "db"], hidden, override, timeout=180)
    db_id = _service_id(project, env_file, "db", hidden, override)
    deadline = time.monotonic() + 90
    provision = None
    while time.monotonic() < deadline:
        if _health(db_id, hidden) == "healthy":
            raise AssertionError("unprovisioned application role became healthy")
        ready = _output(
            [
                "docker",
                "exec",
                db_id,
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
            secrets_to_hide=hidden,
        )
        if ready.returncode != 0:
            time.sleep(1)
            continue
        provision = _output(
            ["docker", "exec", db_id, "/docker-entrypoint-initdb.d/01-create-app-role.sh"],
            secrets_to_hide=hidden,
        )
        if provision.returncode == 0:
            break
        time.sleep(1)
    else:
        details = "" if provision is None else provision.stdout + provision.stderr
        raise AssertionError(_redact(details, hidden)[-4000:])
    assert provision is not None
    _assert_hidden(provision.stdout + provision.stderr, hidden)
    _wait_health(db_id, "healthy", hidden, timeout=40)
    assert _marker(db_id, hidden) == "kept"
    logged_in = _network_sql(
        f"{project}_default",
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT current_user",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)
    assert logged_in.stdout.strip() == "marketplace_app"


def test_compatible_existing_role_allows_compose_startup(tmp_path, api_image: str) -> None:
    assert api_image == IMAGE
    admin_password = _generated_test_password()
    app_password = _generated_test_password()
    hidden = [admin_password, app_password]
    volume = _seed_volume(
        admin_password,
        app_password,
        hidden,
        lambda container: _install_app_role(
            container,
            app_password,
            "GRANT CONNECT ON DATABASE marketplace TO marketplace_app;",
            hidden,
        ),
    )
    project = f"marketplace-dbtest-{uuid.uuid4().hex[:10]}"
    env_file = _write_compose_env(tmp_path, admin_password, app_password)
    port = _loopback_port()
    override = _write_override(tmp_path, volume_name=volume, api_port=port)
    _owned("compose", f"{env_file}|{project}")
    _compose(
        project,
        env_file,
        ["up", "-d", "--no-build", "--wait", "--wait-timeout", "120"],
        hidden,
        override,
        timeout=180,
    )
    db_id = _service_id(project, env_file, "db", hidden, override)
    assert _health(db_id, hidden) == "healthy"
    assert _memberships(db_id, hidden) == ""
    assert _marker(db_id, hidden) == "kept"
    from urllib.request import urlopen

    deadline = time.monotonic() + 30
    body = ""
    while time.monotonic() < deadline:
        try:
            with urlopen(f"http://127.0.0.1:{port}/api/v1/info", timeout=3) as response:
                body = response.read().decode()
        except Exception:
            time.sleep(1)
            continue
        if body:
            break
    assert body == '{"service":"marketplace-backend-platform","api_version":"v1"}'
    logged_in = _network_sql(
        f"{project}_default",
        "marketplace_app",
        app_password,
        "marketplace",
        "SELECT current_user",
        hidden,
    )
    assert logged_in.returncode == 0, _redact(logged_in.stderr, hidden)
    assert _marker(db_id, hidden) == "kept"


def test_password_rotation_preserves_the_volume_until_containers_are_recreated(
    tmp_path,
    api_image: str,
) -> None:
    assert api_image == IMAGE
    admin_password = _generated_test_password()
    original_password = _generated_test_password()
    updated_password = _generated_test_password()
    hidden = [admin_password, original_password, updated_password]
    project = f"marketplace-dbtest-{uuid.uuid4().hex[:10]}"
    env_file = _write_compose_env(tmp_path, admin_password, original_password)
    port = _loopback_port()
    override = _write_override(tmp_path, api_port=port)
    _owned("compose", f"{env_file}|{project}")
    _compose(
        project,
        env_file,
        ["up", "-d", "--no-build", "--wait", "--wait-timeout", "120"],
        hidden,
        override,
        timeout=180,
    )
    db_id = _service_id(project, env_file, "db", hidden, override)
    api_id = _service_id(project, env_file, "api", hidden, override)
    _local_sql(
        db_id,
        "marketplace_admin",
        "marketplace",
        "CREATE TABLE preserved_marker (id integer PRIMARY KEY, note text NOT NULL);"
        "INSERT INTO preserved_marker (id, note) VALUES (1, 'kept');",
        hidden,
    )
    _assert_container_env(db_id, "APP_DB_PASSWORD", original_password, hidden)
    _assert_container_env(api_id, "MARKETPLACE_DB_PASSWORD", original_password, hidden)
    _set_stored_password(db_id, updated_password, hidden)
    env_file.write_text(
        "\n".join(
            [
                "POSTGRES_DB=marketplace",
                "POSTGRES_USER=marketplace_admin",
                f"POSTGRES_PASSWORD={admin_password}",
                f"APP_DB_PASSWORD={updated_password}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    os.chmod(env_file, 0o600)
    _compose(project, env_file, ["restart"], hidden, override, timeout=120)
    assert _service_id(project, env_file, "db", hidden, override) == db_id
    assert _service_id(project, env_file, "api", hidden, override) == api_id
    _assert_container_env(db_id, "APP_DB_PASSWORD", original_password, hidden)
    _assert_container_env(api_id, "MARKETPLACE_DB_PASSWORD", original_password, hidden)
    assert _marker(db_id, hidden) == "kept"
    updated_login = _network_sql(
        f"{project}_default",
        "marketplace_app",
        updated_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    original_login = _network_sql(
        f"{project}_default",
        "marketplace_app",
        original_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    assert updated_login.returncode == 0, _redact(updated_login.stderr, hidden)
    assert original_login.returncode != 0
    _compose(
        project,
        env_file,
        ["up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "120"],
        hidden,
        override,
        timeout=180,
    )
    recreated_db = _service_id(project, env_file, "db", hidden, override)
    recreated_api = _service_id(project, env_file, "api", hidden, override)
    assert recreated_db != db_id
    assert recreated_api != api_id
    _assert_container_env(recreated_db, "APP_DB_PASSWORD", updated_password, hidden)
    _assert_container_env(recreated_api, "MARKETPLACE_DB_PASSWORD", updated_password, hidden)
    assert _marker(recreated_db, hidden) == "kept"
    volume = _run(
        ["docker", "volume", "inspect", f"{project}_postgres_data"],
        secrets_to_hide=hidden,
    )
    assert volume.returncode == 0
    recreated_login = _network_sql(
        f"{project}_default",
        "marketplace_app",
        updated_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    stale_login = _network_sql(
        f"{project}_default",
        "marketplace_app",
        original_password,
        "marketplace",
        "SELECT 1",
        hidden,
    )
    assert recreated_login.returncode == 0, _redact(recreated_login.stderr, hidden)
    assert stale_login.returncode != 0
    _assert_hidden(recreated_login.stdout + recreated_login.stderr, hidden)
