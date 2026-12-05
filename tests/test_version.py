"""pyproject version must match the newest released CHANGELOG entry."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]
# Hand-written `## [X.Y.Z] - DATE` or release-please `## [X.Y.Z](compare-url) (DATE)`.
RELEASED = re.compile(
    r"^## \[(\d+\.\d+\.\d+)\](?: - \d{4}-\d{2}-\d{2}|\([^)]*\) \(\d{4}-\d{2}-\d{2}\))$", re.M
)


def test_pyproject_version_matches_changelog():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    released = RELEASED.findall((ROOT / "CHANGELOG.md").read_text())
    assert released, "CHANGELOG.md has no released version"
    assert released[0] == version


def test_release_please_heading_is_a_released_version():
    generated = "## [0.6.0](https://github.com/o/r/compare/v0.5.1...v0.6.0) (2026-12-05)"
    changelog = f"# Changelog\n\n{generated}\n\n## [0.5.1] - 2026-11-14\n"
    assert RELEASED.findall(changelog) == ["0.6.0", "0.5.1"]
