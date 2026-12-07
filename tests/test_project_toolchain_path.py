"""The project stores where the toolchain lives relative to itself, never as an absolute path."""

import json
import os
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
installer = runpy.run_path(str(ROOT / "scripts/install_project.py"))
apply, update = installer["apply"], installer["update"]


def toolchain_line(project):
    lines = (project / "config/local.env").read_text().splitlines()
    return next(line for line in lines if line.startswith("PLANE_TOOLCHAIN="))


def session(shim, cwd):
    """The shim's session message; it says "invalid" when the toolchain cannot be found."""
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    done = subprocess.run(  # noqa: S603 - fixed local shim
        [bash, str(shim), "session"], env=env, cwd=cwd, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["systemMessage"]


def git(cwd, *args):
    subprocess.run(  # noqa: S603 - fixed argv in a temporary repository
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_apply_stores_the_toolchain_relative_to_the_project(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    value = toolchain_line(project).removeprefix("PLANE_TOOLCHAIN=")
    assert not os.path.isabs(value)
    assert (project / value).resolve() == ROOT
    message = session(project / ".plane/plane.sh", project)
    assert "invalid" not in message
    assert "Plane: disabled" in message


def test_a_linked_worktree_resolves_the_main_checkouts_relative_value(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main", "--template=")
    apply(main)
    git(main, "add", ".plane", ".mcp.json", ".codex", ".claude", "AGENTS.md", "CLAUDE.md")
    git(main, "commit", "-q", "-m", "install")
    # A different depth, so resolving against the worktree instead of main would miss.
    linked = tmp_path / "deeper/still/linked"
    git(main, "worktree", "add", "-q", str(linked))
    assert not (linked / "config/local.env").exists()
    message = session(linked / ".plane/plane.sh", linked)
    assert "invalid" not in message


def test_update_makes_an_absolute_value_for_this_toolchain_relative(tmp_path):
    apply(tmp_path)
    local = tmp_path / "config/local.env"
    before = f"# kept\nPLANE_TOOLCHAIN={ROOT}\nPLANE_WORKSPACE=demo\nPLANE_ENABLED=false\n"
    local.write_text(before)
    update(tmp_path)
    after = local.read_text()
    relative = os.path.relpath(ROOT, tmp_path.resolve())
    assert after == before.replace(f"PLANE_TOOLCHAIN={ROOT}", f"PLANE_TOOLCHAIN={relative}")
    assert local.stat().st_mode & 0o777 == 0o600


def test_update_leaves_an_absolute_value_for_another_toolchain(tmp_path):
    apply(tmp_path)
    local = tmp_path / "config/local.env"
    before = f"PLANE_TOOLCHAIN={tmp_path / 'other'}\nPLANE_ENABLED=false\n"
    local.write_text(before)
    update(tmp_path)
    assert local.read_text() == before


def test_an_absolute_value_from_an_older_install_still_works(tmp_path):
    apply(tmp_path)
    (tmp_path / "config/local.env").write_text(f"PLANE_TOOLCHAIN={ROOT}\nPLANE_ENABLED=false\n")
    assert "invalid" not in session(tmp_path / ".plane/plane.sh", tmp_path)


def test_doctor_accepts_a_relative_value(tmp_path):
    apply(tmp_path)
    found = installer["local_findings"](tmp_path.resolve(), {}, True)
    assert not [text for _, text in found if "PLANE_TOOLCHAIN" in text]
