"""The local environment file and the toolchain path recorded for a project."""

import contextlib
import os
import re
import sys
from pathlib import Path

from .constants import SETTING_NAMES, SOURCE
from .receipt import guard


def toolchain_line(toolchain):
    """The PLANE_TOOLCHAIN line for a path; ValueError when a reader would see another path."""
    line = f"PLANE_TOOLCHAIN={toolchain}"
    if any(ord(c) < 32 or ord(c) == 127 for c in str(toolchain)):
        raise ValueError("toolchain: control characters are not allowed")
    if env_values(line) != {"PLANE_TOOLCHAIN": str(toolchain)}:
        raise ValueError(
            f"toolchain: {toolchain} cannot be read back from local.env. Use a path without "
            'surrounding spaces or quotes and without a space followed by "#"'
        )
    return line


def local_env(toolchain, values):
    """New local.env text. A toolchain of None writes no PLANE_TOOLCHAIN line, so the shim finds
    the toolchain deployed in the user data directory at run time."""
    lines = ["PLANE_ENABLED=false"]
    if toolchain is not None:
        lines.insert(0, toolchain_line(toolchain))
    for name, value in values.items():
        if value is not None:
            if not value or any(c.isspace() or c in "\"'#$`\\" for c in value):
                raise ValueError(f"{name}: invalid value")
            lines.append(f"{name}={value}")
    return (
        "# Non-secret local Plane values. Never put PLANE_API_KEY here.\n" + "\n".join(lines) + "\n"
    )


def relative_toolchain(toolchain, target):
    """The toolchain as a path relative to the project, so local.env names no absolute path.

    plane.sh and doctor resolve it against the checkout that holds the local.env file."""
    return os.path.relpath(Path(toolchain).resolve(), target)


RELEASE_DIRECTORY = re.compile(r"plane-mcp-[a-z]+-v\d+(?:\.\d+)*")


def release_key(path):
    """Sort key of a release directory's version, so 0.10.0 sorts after 0.9.0.

    It orders versions as plane_newer does in templates/project/lib/release.sh, which must work
    before Python is available: non-digits inside a part are ignored, and a missing part counts
    as 0. tests/test_shared_rules.py runs both against the same cases."""
    version = Path(str(path)).name.rpartition("-v")[2]
    key = [int(re.sub(r"[^0-9]", "", part) or 0) for part in version.split(".")]
    while key and key[-1] == 0:
        key.pop()
    return tuple(key)


def release_version(path):
    """The numeric version of a plane-mcp-<platform>-v<version> directory name, else None."""
    found = RELEASE_DIRECTORY.fullmatch(Path(str(path)).name)
    return release_key(path) if found else None


def with_relative_toolchain(text, target, notes=None):
    """local.env text with PLANE_TOOLCHAIN brought in line with the deployed toolchain.

    A value that names an extracted release directory (plane-mcp-<platform>-v<version>) is
    removed, so the shim finds the newest deployed release itself; each removal adds a line to
    notes. An absolute value for the toolchain that is running becomes relative. Any other value,
    which names a checkout the owner chose, and every other line, is left as it is."""
    lines = text.splitlines(keepends=True)
    kept = []
    for line in lines:
        value = env_values(line).get("PLANE_TOOLCHAIN")
        if not value:
            kept.append(line)
            continue
        if release_version(value) is not None:
            if notes is not None:
                notes.append(
                    f"PLANE_TOOLCHAIN removed: it named the release directory {value}. The shim "
                    "now finds the newest deployed release."
                )
            continue
        resolved = Path(value) if os.path.isabs(value) else target / value
        if os.path.isabs(value) and resolved.resolve() == SOURCE:
            ending = line[len(line.rstrip("\r\n")) :]
            # The absolute value works, so keep it when the relative one could not be read back.
            with contextlib.suppress(ValueError):
                line = toolchain_line(relative_toolchain(SOURCE, target)) + ending
        kept.append(line)
    return "".join(kept)


def local_path(target):
    """config/local.env; .plane/local.env only for an install not yet moved (never both)."""
    config = guard(target, "config/local.env")
    legacy = guard(target, ".plane/local.env")
    return legacy if legacy.exists() and not config.exists() else config


def missing_values(text):
    """Names of the settings still unset or empty in local.env text (values are never shown)."""
    found = env_values(text)
    return [name for name in SETTING_NAMES if not found.get(name)]


def env_values(text):
    """The PLANE_ assignments in local.env text, normalised as the shim and session read them."""
    return dict(session_reader().assignments(text, ("PLANE_[A-Z_]+",)))


def session_reader():
    """The session module, loaded from the toolchain so the installer shares its env parser."""
    import importlib.util  # noqa: PLC0415 - only needed once

    name = "_plane_session_reader"
    if name not in sys.modules:
        path = SOURCE / "src/plane_toolchain/session.py"
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]
