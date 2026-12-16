"""Isolation shared by marketplace tests."""

import os

import pytest


@pytest.fixture(autouse=True)
def isolated_marketplace_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Hide the developer environment from configuration loading.

    Marketplace variables are removed, including case variants. The working
    directory becomes an empty temporary directory so a repository ``.env``
    is not read.
    """
    for name in list(os.environ):
        if name.casefold().startswith("marketplace_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
