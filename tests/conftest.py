"""Test configuration: shared support modules get pytest's assertion introspection."""

import pytest

for name in (
    "support_pages_backend",
    "support_pages_deploy",
    "support_workspace_rename_backend",
    "support_workspace_rename_deploy",
    "support_workspace_rename_hardening",
):
    pytest.register_assert_rewrite(name)


@pytest.fixture(autouse=True)
def armed_hangs_fired():
    """A hang_after that never fired means the timeout path was not tested."""
    import support_pages_deploy

    support_pages_deploy.ARMED.clear()
    yield
    unfired = [state for state in support_pages_deploy.ARMED if not state["fired"]]
    assert not unfired, "hang_after armed but never fired"
