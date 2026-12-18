"""The shell reader accepts the same password-file bytes as MigrationSettings."""

import os
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from marketplace.core.migration_config import MigrationSettings

_REPO = Path(__file__).resolve().parents[1]
_LIBRARY = _REPO / "docker" / "postgres" / "migration-password-file.sh"
_PASSWORDS = (
    "abc$xyz",
    "keep$$dollars",
    "abc${ZZ_MISSING}xyz",
    "${DEFINED_NOT_THIS}",
    "100% sure",
    "quote'and\"quote",
    "back\\slash",
    " \tlead-and-trail\t ",
    " \tkeep$one$$two${DEFINED_NOT_THIS}${UNDEF_ALSO}100% 'q\"\\end\t ",
)


def _shell(
    script: str,
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _reader_env(path: Path | None, *, direct: str | None = None, file_set: bool = True) -> dict[str, str]:
    env = os.environ.copy()
    for name in list(env):
        if name.startswith("MARKETPLACE_MIGRATION_DB_PASSWORD"):
            env.pop(name, None)
    env["DEFINED_NOT_THIS"] = "expanded-value"
    env["LIBRARY"] = str(_LIBRARY)
    if file_set and path is not None:
        env["PASSWORD_FILE"] = str(path)
    if direct is not None:
        env["DIRECT_PASSWORD"] = direct
    return env


def _read_file(path: Path) -> subprocess.CompletedProcess[str]:
    script = """
set -euo pipefail
source "$LIBRARY"
export MARKETPLACE_MIGRATION_DB_PASSWORD_FILE="$PASSWORD_FILE"
unset MARKETPLACE_MIGRATION_DB_PASSWORD
resolve_migration_password_source
if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD_FILE+x}" == "x" ]]; then
  exit 3
fi
printf '%s' "$MARKETPLACE_MIGRATION_DB_PASSWORD"
"""
    return _shell(script, env=_reader_env(path))


def _python_password(path: Path) -> str:
    settings = MigrationSettings(
        _env_file=None,
        db_host="db.example",
        db_name="marketplace",
        migration_db_user="marketplace_migrator",
        migration_db_password_file=str(path),
    )
    return settings.migration_db_password.get_secret_value()


@pytest.mark.parametrize("password", _PASSWORDS)
@pytest.mark.parametrize("ending", (b"", b"\n", b"\r\n"))
def test_shell_reader_matches_python(tmp_path: Path, password: str, ending: bytes) -> None:
    path = tmp_path / "migration-password"
    path.write_bytes(password.encode() + ending)

    result = _read_file(path)

    assert result.returncode == 0, result.stderr
    assert result.stdout == password
    assert result.stdout == _python_password(path)
    assert "expanded-value" not in result.stdout
    assert password not in result.stderr


@pytest.mark.parametrize(
    ("contents", "phrase"),
    [
        (b"", "empty or whitespace-only"),
        (b"\n", "empty or whitespace-only"),
        (b"\r\n", "empty or whitespace-only"),
        (b"   ", "empty or whitespace-only"),
        (b" \t\n", "empty or whitespace-only"),
        (b"\t", "empty or whitespace-only"),
        ("\u00a0\u00a0".encode(), "empty or whitespace-only"),
        ("\u3000".encode(), "empty or whitespace-only"),
        ("\u0085".encode(), "empty or whitespace-only"),
        (b"top\nbottom\n", "single line"),
        (b"top\r\nbottom\r\n", "single line"),
        (b"trailing\n\n", "single line"),
        (b"carriage\r", "single line"),
        ("line\u2028break\n".encode(), "single line"),
        ("line\u2029break".encode(), "single line"),
        (b"has\x00nul\n", "NUL"),
        (b"bad\xff", "valid UTF-8"),
    ],
)
def test_shell_reader_rejects_malformed_files_without_contents(
    tmp_path: Path,
    contents: bytes,
    phrase: str,
) -> None:
    path = tmp_path / "migration-password"
    path.write_bytes(contents)
    result = _read_file(path)
    rendered = result.stdout + result.stderr

    assert result.returncode != 0
    assert phrase in result.stderr
    for leaked in ("top", "bottom", "trailing", "carriage", "break", "has", "bad"):
        assert leaked not in rendered
    with pytest.raises(ValidationError) as exc_info:
        _python_password(path)
    assert phrase in str(exc_info.value)


def test_shell_reader_rejects_missing_directory_and_unreadable_files(tmp_path: Path) -> None:
    missing = tmp_path / "missing-password"
    sentinel = "unreadable-file-sentinel"
    unreadable = tmp_path / "unreadable"
    unreadable.write_bytes(sentinel.encode() + b"\n")
    unreadable.chmod(0)
    try:
        missing_result = _read_file(missing)
        directory_result = _read_file(tmp_path)
        unreadable_result = _read_file(unreadable)
    finally:
        unreadable.chmod(0o600)

    assert missing_result.returncode != 0
    assert f"does not exist: {missing}" in missing_result.stderr
    assert directory_result.returncode != 0
    assert "is not a file" in directory_result.stderr
    assert unreadable_result.returncode != 0
    assert "not readable" in unreadable_result.stderr
    assert sentinel not in unreadable_result.stdout + unreadable_result.stderr


def test_shell_reader_rejects_a_blank_path_and_both_sources(tmp_path: Path) -> None:
    sentinel = "ambiguous-password-sentinel"
    missing = tmp_path / "not-read"
    blank = _shell(
        """
set -euo pipefail
source "$LIBRARY"
export MARKETPLACE_MIGRATION_DB_PASSWORD_FILE="   "
unset MARKETPLACE_MIGRATION_DB_PASSWORD
resolve_migration_password_source
""",
        env=_reader_env(None, file_set=False),
    )
    both = _shell(
        """
set -euo pipefail
source "$LIBRARY"
export MARKETPLACE_MIGRATION_DB_PASSWORD="$DIRECT_PASSWORD"
export MARKETPLACE_MIGRATION_DB_PASSWORD_FILE="$PASSWORD_FILE"
resolve_migration_password_source
""",
        env=_reader_env(missing, direct=sentinel),
    )

    assert blank.returncode != 0
    assert "path must not be empty" in blank.stderr
    assert both.returncode != 0
    assert "set only one of" in both.stderr
    assert "does not exist" not in both.stderr
    assert sentinel not in both.stdout + both.stderr


def test_shell_reader_keeps_a_direct_password_literal() -> None:
    password = " \tkeep$one$$two${DEFINED_NOT_THIS} "
    result = _shell(
        """
set -euo pipefail
source "$LIBRARY"
export MARKETPLACE_MIGRATION_DB_PASSWORD="$DIRECT_PASSWORD"
unset MARKETPLACE_MIGRATION_DB_PASSWORD_FILE
resolve_migration_password_source
if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD_FILE+x}" == "x" ]]; then
  exit 3
fi
printf '%s' "$MARKETPLACE_MIGRATION_DB_PASSWORD"
""",
        env=_reader_env(None, direct=password, file_set=False),
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == password


def test_shell_reader_leaves_an_unset_password_unset() -> None:
    result = _shell(
        """
set -euo pipefail
source "$LIBRARY"
unset MARKETPLACE_MIGRATION_DB_PASSWORD
unset MARKETPLACE_MIGRATION_DB_PASSWORD_FILE
resolve_migration_password_source
if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD+x}" == "x" ]]; then
  exit 3
fi
""",
        env=_reader_env(None, file_set=False),
    )

    assert result.returncode == 0, result.stderr


def test_whitespace_around_a_real_password_is_preserved(tmp_path: Path) -> None:
    password = " \u00a0keep me\u3000 "
    path = tmp_path / "migration-password"
    path.write_bytes(password.encode())

    result = _read_file(path)

    assert result.returncode == 0, result.stderr
    assert result.stdout == password
    assert result.stdout == _python_password(path)
