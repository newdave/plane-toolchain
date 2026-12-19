"""Rules the shim keeps in shell, because it runs before Python, give the same answers in Python.

tests/test_project_env_parser.py does the same for the lines of local.env.
"""

import subprocess
from pathlib import Path

import pytest
from support_installer import load_installer

from plane_toolchain import session

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "templates/project/lib"
installer = load_installer()
release_key = installer["release_key"]
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org"]


def bash(script, cwd):
    return subprocess.run(  # noqa: S603 - fixed argv
        ["bash", "-c", script],  # noqa: S607
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def git(cwd, *argv):
    subprocess.run([*GIT, *argv], cwd=cwd, check=True, capture_output=True)  # noqa: S603


@pytest.mark.parametrize(
    ("low", "high"),
    [
        ("0.9.9", "0.10.0"),
        ("1.9.9", "2"),
        ("0.9", "0.9.1"),
        ("0.29.0", "0.29.0-rc1"),
        ("08.1", "9.0"),
    ],
)
def test_both_order_versions_alike(tmp_path, low, high):
    newer = f'. "{LIB}/release.sh"; plane_newer '
    assert bash(newer + f"{high} {low}", tmp_path).returncode == 0
    assert bash(newer + f"{low} {high}", tmp_path).returncode == 1
    assert release_key(f"plane-mcp-cloud-v{low}") < release_key(f"plane-mcp-cloud-v{high}")


@pytest.mark.parametrize(("a", "b"), [("0.9", "0.9.0"), ("1", "1.0.0"), ("0.10.0", "0.10.0")])
def test_both_treat_a_missing_part_as_zero(tmp_path, a, b):
    newer = f'. "{LIB}/release.sh"; plane_newer '
    assert bash(newer + f"{a} {b}", tmp_path).returncode == 1
    assert bash(newer + f"{b} {a}", tmp_path).returncode == 1
    assert release_key(f"plane-mcp-cloud-v{a}") == release_key(f"plane-mcp-cloud-v{b}")


def test_both_pick_the_same_one_of_two_equal_versions(tmp_path):
    data = tmp_path / "data"
    for version in ("0.9.0", "0.9"):
        reader = data / f"plane-mcp-cloud-v{version}/src/plane_toolchain/session.py"
        reader.parent.mkdir(parents=True)
        reader.write_text("")
    shell = bash(f'. "{LIB}/release.sh"; plane_newest_release "{data}"', tmp_path).stdout
    found = installer["resolve_without_pin"]({"XDG_DATA_HOME": str(data)}, tmp_path)
    assert str(found[0]) == shell


def checkout(tmp_path, kind):
    """A directory of the given kind, and the main checkout both readers must report for it."""
    main = tmp_path / "main"
    main.mkdir()
    if kind == "no repository":
        return main, None
    git(main, "init", "-q", "-b", "main")
    git(main, "commit", "-q", "--allow-empty", "-m", "i")
    if kind == "main checkout":
        return main, None
    if kind == "copy nested in another repository":
        nested = main / "vendor/project"
        nested.mkdir(parents=True)
        return nested, None
    if kind == "worktree of a bare repository":
        git(tmp_path, "clone", "-q", "--bare", "main", "bare")
        git(tmp_path / "bare", "worktree", "add", "-q", str(tmp_path / "linked"), "main")
        return tmp_path / "linked", None
    git(main, "worktree", "add", "-q", str(tmp_path / "linked"))
    if kind == "linked worktree":
        return tmp_path / "linked", main
    (tmp_path / "alias").symlink_to(tmp_path / "linked")
    return tmp_path / "alias", main


@pytest.mark.parametrize(
    "kind",
    [
        "no repository",
        "main checkout",
        "copy nested in another repository",
        "worktree of a bare repository",
        "linked worktree",
        "linked worktree reached through a symlink",
    ],
)
def test_both_find_the_same_main_checkout(tmp_path, kind):
    root, expected = checkout(tmp_path, kind)
    done = bash(
        f'. "{LIB}/localenv.sh"; root="{root}"; plane_find_local_env; printf "%s" "$main"', tmp_path
    )
    assert done.returncode == 0, done.stderr
    found = session.main_checkout(root)
    assert str(found or "") == done.stdout
    assert (found and found.resolve()) == (expected and expected.resolve())


def test_the_installer_uses_the_session_readers_rule(tmp_path):
    root, expected = checkout(tmp_path, "linked worktree")
    assert installer["main_checkout"](root).resolve() == expected.resolve()
