"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def isolated_data_directory(tmp_path_factory, monkeypatch):
    """Keep every test out of the real user data directory.

    The installer deploys the toolchain under XDG_DATA_HOME, so each test gets its own empty
    one, outside the project directories that the tests create under tmp_path."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("xdg-data")))


@pytest.fixture(autouse=True)
def isolated_cache_directory(tmp_path_factory, monkeypatch):
    """Keep the shared rate-budget state out of the real user cache and out of other tests."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("xdg-cache")))


@pytest.fixture(autouse=True)
def isolated_mise_state(tmp_path_factory, monkeypatch):
    """Keep the installer's `mise trust` out of the real mise trust store.

    The installer trusts each toolchain copy it deploys, and those copies sit in temporary
    directories during the tests."""
    state = tmp_path_factory.mktemp("xdg-state")
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("MISE_STATE_DIR", str(state / "mise"))
