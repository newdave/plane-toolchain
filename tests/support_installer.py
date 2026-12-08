"""Load the installer package the way the project tests use it: one namespace of its names.

The installer lives in scripts/plane_install. Tests read its functions and constants by name
and patch a function's own module through `function.__globals__`, so this collects every name
the package modules define into one dictionary. An imported name is the same object as the
one in its defining module.
"""

import importlib
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
MODULES = (
    "constants",
    "kinds",
    "receipt",
    "localenv",
    "release",
    "apply",
    "label",
    "update",
    "revert",
    "skills",
    "doctor",
    "key",
    "cli",
)


def load_installer():
    """The names of every installer module, keyed by name."""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    names = {}
    for module in MODULES:
        for name, value in vars(importlib.import_module(f"plane_install.{module}")).items():
            if not name.startswith("__"):
                names.setdefault(name, value)
    return names
