"""Install/remove Plane MCP and task-management integration in another project.

Stdlib only, so an external checkout can run it with any python3 >= 3.11:

    python3 /path/to/plane-toolchain/scripts/install_project.py apply .
    python3 /path/to/plane-toolchain/scripts/install_project.py label .
    python3 /path/to/plane-toolchain/scripts/install_project.py doctor . [--fix]
    python3 /path/to/plane-toolchain/scripts/install_project.py skills-install .
    python3 /path/to/plane-toolchain/scripts/install_project.py revert .

Every change is recorded in .plane/install.json. Apply installs the project skill and the
example GitHub Actions workflows by default, alongside the rest of the Plane integration,
and never overwrites an existing file at any of those paths unless --force is given.
Revert removes only what is still exactly as installed.
"""

import sys
from pathlib import Path

# The installer lives in the plane_install package beside this script. Put that directory
# first so a release extracted anywhere runs the package it shipped with.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# The installer shares the toolchain's stdlib-only modules, also where nothing is installed.
sys.path.insert(1, str(Path(__file__).resolve().parents[1] / "src"))

from plane_install.cli import main  # noqa: E402 - needs the path set above

if __name__ == "__main__":
    main()
