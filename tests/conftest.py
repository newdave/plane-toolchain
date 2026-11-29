"""Test configuration: shared support modules get pytest's assertion introspection."""

import sys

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
def armed_hangs_fired(request):
    """A hang_after that never fired means the timeout path was not tested."""
    failed = request.session.testsfailed
    yield
    if "support_pages_deploy" not in sys.modules:
        return
    support_pages_deploy = sys.modules["support_pages_deploy"]
    armed = list(support_pages_deploy.ARMED)
    support_pages_deploy.ARMED.clear()
    if request.session.testsfailed > failed:
        return  # a failing test reports its own error; no second one
    unfired = [state for state in armed if not state["fired"]]
    assert not unfired, "hang_after armed but never fired"
