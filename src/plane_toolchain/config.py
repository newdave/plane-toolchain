"""Change only the host-local Plane enable switch; never touch encrypted settings."""

import json
import os
import re
import sys
from pathlib import Path

from plane_toolchain.atomic import write_atomic
from plane_toolchain.session import assignments


def set_enabled(path: Path, enabled: bool, *, restore: bool = True, backup: Path | None = None):
    if path.is_symlink():
        raise ValueError("Refusing a symlinked local configuration")
    if not path.exists() and (path.parent.parent / ".deploy/env").exists():
        raise ValueError("Refusing to shadow legacy .deploy/env; migrate to config/local.env first")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = path.read_text() if path.exists() else ""
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Cannot read local configuration: {error}") from error
    # Keep the first activation baseline: repeated apply/revert must remain idempotent.
    backup = backup or path.parent.parent / ".agent-state/plane/enable-backup.json"
    if backup.is_symlink() or backup.parent.is_symlink():
        raise ValueError("Refusing symlinked Plane backup")
    if enabled and not backup.exists():
        previous = [value for _, value in assignments(text, ("PLANE_ENABLED",))]
        if any(value not in {"true", "false"} for value in previous):
            raise ValueError("PLANE_ENABLED must be a literal true or false before activation")
        backup.parent.mkdir(parents=True, exist_ok=True)
        saved = {"enabled": bool(previous) and previous[-1] == "true"}
        write_atomic(backup, json.dumps(saved).encode(), 0o600)
    if not enabled and restore and backup.exists():
        saved = json.loads(backup.read_text())
        if not isinstance(saved.get("enabled"), bool):
            raise ValueError("Invalid Plane activation backup")
        enabled = saved["enabled"]
    text = re.sub(r"(?m)^\s*(?:export\s+)?PLANE_ENABLED=.*(?:\n|$)", "", text)
    text = (
        (text.rstrip("\n") + "\n" if text.strip() else "")
        + "PLANE_ENABLED="
        + str(enabled).lower()
        + "\n"
    )
    write_atomic(path, text.encode(), 0o600)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"apply", "revert", "enable", "disable"}:
        sys.exit("Expected apply, revert, enable or disable")
    # Installed projects keep the switch and its baseline in their ignored config/ directory.
    # One not yet migrated keeps both under .plane/ until config/local.env exists.
    root = os.environ.get("PLANE_CONFIG_ROOT")
    home = "config"
    if (
        root
        and Path(root, ".plane/local.env").exists()
        and not Path(root, "config/local.env").exists()
    ):
        home = ".plane"
    try:
        set_enabled(
            Path(root, home, "local.env") if root else Path("config/local.env"),
            sys.argv[1] in {"apply", "enable"},
            restore=sys.argv[1] != "disable",
            backup=Path(root, home, "enable-backup.json") if root else None,
        )
    except (ValueError, OSError) as error:
        sys.exit(f"plane {sys.argv[1]} failed: {error}")
