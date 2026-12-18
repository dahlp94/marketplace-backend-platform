"""Opt-in PostgreSQL readiness checks.

Set MARKETPLACE_RUN_DB_INTEGRATION=1 to run them. Disposable resources use
the marketplace-dbtest- prefix and are removed afterward. They do not use
migration credentials or the developer's Compose volume.
"""

import os
import secrets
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
IMAGE = "marketplace-backend-platform:local"
POSTGRES_IMAGE = "postgres:18.7-trixie"
_OWNED: list[tuple[str, str]] = []


class _ProbeTransportError(Exception):
    """The readiness probe could not complete an HTTP request."""


_FETCH = """
import urllib.error
import urllib.request

def fetch(path):
    try:
        with urllib.request.urlopen("http://api:8000" + path, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()

for path in ("/health", "/ready"):
    status, body = fetch(path)
    print(f"{path} {status} {body}")
"""


def _owned(kind: str, name: str) -> str:
    if not name.startswith("marketplace-dbtest-"):
        raise RuntimeError(f"refusing to track an unrelated Docker name: {name}")
    _OWNED.append((kind, name))
    return name


def _token(kind: str) -> str:
    return _owned(kind, f"marketplace-dbtest-{kind}-{uuid.uuid4().hex[:10]}")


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
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    del secrets_to_hide
    env = None
    if disposable_credentials is not None:
        env = os.environ.copy()
        env.update(disposable_credentials)
    return subprocess.run(
        args,
        text=True,
        capture_output=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def _run(
    args: list[str],
    *,
    secrets_to_hide: list[str],
    disposable_credentials: dict[str, str] | None = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    result = _output(
        args,
        secrets_to_hide=secrets_to_hide,
        disposable_credentials=disposable_credentials,
        timeout=timeout,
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


def _wait_postgres(container: str, secrets_to_hide: list[str]) -> None:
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


def _probe(
    network: str,
    image: str,
    secrets_to_hide: list[str],
) -> dict[str, tuple[int, str]]:
    result = _output(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            network,
            "--entrypoint",
            "python",
            image,
            "-c",
            _FETCH,
        ],
        secrets_to_hide=secrets_to_hide,
        timeout=70,
    )
    if result.returncode != 0:
        details = _redact(f"{result.stdout}\n{result.stderr}", secrets_to_hide)
        raise _ProbeTransportError(details[-4000:])
    parsed: dict[str, tuple[int, str]] = {}
    for line in result.stdout.splitlines():
        path, status, body = line.split(" ", 2)
        parsed[path] = (int(status), body)
    return parsed


def _assert_hidden(text: str, secrets_to_hide: list[str]) -> None:
    for secret in secrets_to_hide:
        if secret and secret in text:
            raise AssertionError("a disposable credential was exposed")


def _wait_for(
    network: str,
    image: str,
    secrets_to_hide: list[str],
    path: str,
    expected_status: int,
    expected_body: str,
    timeout: int,
) -> tuple[int, str]:
    deadline = time.monotonic() + timeout
    last = (0, "")
    while time.monotonic() < deadline:
        try:
            probed = _probe(network, image, secrets_to_hide)
        except (_ProbeTransportError, subprocess.TimeoutExpired):
            time.sleep(1)
            continue
        last = probed[path]
        _assert_hidden(last[1], secrets_to_hide)
        if last == (expected_status, expected_body):
            return last
        time.sleep(1)
    raise AssertionError(
        _redact(
            f"{path} stayed {last[0]} {last[1]!r}, expected {expected_status} {expected_body}",
            secrets_to_hide,
        )
    )


def test_readiness_follows_postgresql(api_image: str) -> None:
    assert api_image == IMAGE
    network = _token("network")
    volume = _token("volume")
    database = _token("container")
    api = _token("container")
    admin_password = secrets.token_hex(16)
    app_password = secrets.token_hex(16)
    hidden = [admin_password, app_password]
    _run(
        ["docker", "network", "create", "--label", "marketplace-db-test=1", network],
        secrets_to_hide=hidden,
    )
    _run(
        ["docker", "volume", "create", "--label", "marketplace-db-test=1", volume],
        secrets_to_hide=hidden,
    )
    _run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            database,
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
            f"{SCRIPT}:/docker-entrypoint-initdb.d/01-create-app-role.sh:ro",
            "-v",
            f"{VALIDATOR}:/usr/local/bin/validate-app-role.sh:ro",
            "-v",
            f"{PASSWORD_LIB}:/usr/local/bin/migration-password-file.sh:ro",
            POSTGRES_IMAGE,
        ],
        secrets_to_hide=hidden,
        disposable_credentials={
            "POSTGRES_PASSWORD": admin_password,
            "APP_DB_PASSWORD": app_password,
        },
    )
    _wait_postgres(database, hidden)
    _run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            api,
            "--network",
            network,
            "--network-alias",
            "api",
            "--label",
            "marketplace-db-test=1",
            "-e",
            "MARKETPLACE_ENVIRONMENT=test",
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
        disposable_credentials={"MARKETPLACE_DB_PASSWORD": app_password},
    )

    available = _wait_for(
        network,
        api_image,
        hidden,
        "/ready",
        200,
        '{"status":"ready"}',
        60,
    )
    assert available == (200, '{"status":"ready"}')
    health = _probe(network, api_image, hidden)["/health"]
    assert health == (200, '{"status":"ok"}')
    _assert_hidden(health[1], hidden)

    _run(["docker", "stop", "-t", "10", database], secrets_to_hide=hidden, timeout=30)
    stopped = _wait_for(
        network,
        api_image,
        hidden,
        "/ready",
        503,
        '{"status":"unavailable"}',
        90,
    )
    assert stopped == (503, '{"status":"unavailable"}')
    health_while_down = _probe(network, api_image, hidden)["/health"]
    assert health_while_down == (200, '{"status":"ok"}')

    _run(["docker", "start", database], secrets_to_hide=hidden, timeout=30)
    _wait_postgres(database, hidden)
    recovered = _wait_for(
        network,
        api_image,
        hidden,
        "/ready",
        200,
        '{"status":"ready"}',
        60,
    )
    assert recovered == (200, '{"status":"ready"}')

    logs = _output(["docker", "logs", api], secrets_to_hide=hidden)
    combined = logs.stdout + logs.stderr
    _assert_hidden(combined, hidden)
    assert "MARKETPLACE_MIGRATION" not in combined
