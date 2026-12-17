"""Isolate tests from developer marketplace settings and dotenv files."""

import os

import pytest


@pytest.fixture(autouse=True)
def isolated_marketplace_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Clear marketplace variables and run from an empty working directory."""
    for name in list(os.environ):
        if name.casefold().startswith("marketplace_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
