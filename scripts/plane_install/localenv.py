"""The local environment file and the toolchain path recorded for a project."""

import os
import re
import sys
from pathlib import Path

from .constants import SETTING_NAMES, SOURCE
from .receipt import guard


def local_env(toolchain, values):
    if any(ord(c) < 32 or ord(c) == 127 for c in str(toolchain)):
        raise ValueError("toolchain: control characters are not allowed")
    lines = [f"PLANE_TOOLCHAIN={toolchain}", "PLANE_ENABLED=false"]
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


RELEASE_DIRECTORY = re.compile(r"plane-mcp-[a-z]+-v(\d+(?:\.\d+)*)")


def release_version(path):
    """The numeric version of a plane-mcp-<platform>-v<version> directory name, else None."""
    found = RELEASE_DIRECTORY.fullmatch(Path(str(path)).name)
    return tuple(int(part) for part in found[1].split(".")) if found else None


def with_relative_toolchain(text, target, notes=None):
    """local.env text with PLANE_TOOLCHAIN brought up to the toolchain that is running.

    An absolute value for this toolchain becomes relative. A value that names another extracted
    release directory (plane-mcp-<platform>-v<version>) is repointed to this toolchain, so the
    shim does not keep running the release that the owner just replaced; each such change adds
    a line to notes. Any other value, and every other line, is left as it is."""
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        value = env_values(line).get("PLANE_TOOLCHAIN")
        if not value:
            continue
        resolved = Path(value) if os.path.isabs(value) else target / value
        current = resolved.resolve() == SOURCE
        if (os.path.isabs(value) and current) or (
            not current and release_version(value) is not None
        ):
            ending = line[len(line.rstrip("\r\n")) :]
            relative = relative_toolchain(SOURCE, target)
            lines[index] = f"PLANE_TOOLCHAIN={relative}{ending}"
            if notes is not None and not current:
                notes.append(f"PLANE_TOOLCHAIN now names this release ({relative}), not {value}.")
    return "".join(lines)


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
