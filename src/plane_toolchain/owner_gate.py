"""The owner's switch for agent writes that change shared project configuration.

The switch is a project configuration value, ``PLANE_AGENT_CONFIG_WRITES=true`` in the ignored
``config/local.env``. Only the owner sets it. It is read from that file alone: no tool argument,
no exported environment variable and no tracked file can turn it on, because any of those can be
set by the agent that the switch is meant to hold back. A file that git tracks, or that is reached
through a symlink inside the checkout, is ignored for the same reason. A missing, unreadable or different
value means the switch is off. Intake triage and deletion and the state and label writes use it; a new verb joins by being added to
``GATED`` and calling ``guard`` before any connection and ``require`` inside its session.
"""

from pathlib import Path

from plane_toolchain.cli_commands import UsageError
from plane_toolchain.session import assignments, installed_layers, local_layers, trusted
from plane_toolchain.settings import AGENT_CONFIG_WRITES as SWITCH

# The (group, action) pairs that need the switch. Add a verb here to gate it.
GATED = frozenset(
    {("intake", action) for action in ("accept", "decline", "snooze", "duplicate", "delete")}
    | {("project", action) for action in ("create", "update", "unarchive", "update_features")}
    | {("module", "unarchive")}
    | {
        ("task", action)
        for action in (
            "state_create",
            "state_update",
            "state_delete",
            "label_create",
            "label_update",
            "label_delete",
        )
    }
)


def enabled(root: Path | None) -> bool:
    """True only when the project's local configuration file says ``true`` for the switch."""
    if root is None:
        return False
    root = Path(root)
    layers = installed_layers(root) if (root / ".plane/plane.sh").is_file() else local_layers(root)
    value = None
    try:
        for path in layers:
            if path.is_file() and trusted(root, path):
                for _, found in assignments(path.read_text(), (SWITCH,)):
                    value = found
    except (OSError, UnicodeDecodeError):
        return False
    return value == "true"


def require(root: Path | None, what: str) -> None:
    """Refuse ``what`` with a message that names the switch unless the owner has turned it on."""
    if not enabled(root):
        raise UsageError(
            f"{what} is refused: it needs the owner's switch {SWITCH}=true in the project's "
            "config/local.env. Only the owner sets that value; a tool argument or an "
            "environment variable cannot turn it on. Nothing was sent to Plane"
        )


def guard(group: str, action: str, root: Path | None) -> None:
    """Refuse a gated verb before any connection is opened."""
    if (group, action) in GATED:
        require(root, f"{group} {action}")
