"""The project stores where the toolchain lives relative to itself, never as an absolute path."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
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


def test_apply_pins_no_toolchain_and_the_shim_finds_the_deployed_copy(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    assert "PLANE_TOOLCHAIN" not in (project / "config/local.env").read_text()
    message = session(project / ".plane/plane.sh", project)
    assert "invalid" not in message
    assert "Plane: disabled" in message


def test_apply_pins_a_toolchain_only_when_the_caller_names_one(tmp_path):
    apply(tmp_path, toolchain=ROOT)
    value = toolchain_line(tmp_path).removeprefix("PLANE_TOOLCHAIN=")
    assert not os.path.isabs(value)
    assert (tmp_path / value).resolve() == ROOT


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
    env = {"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"]}
    found = installer["local_findings"](tmp_path.resolve(), env, True)
    assert not [text for level, text in found if level != "info" and "PLANE_TOOLCHAIN" in text]


def test_update_removes_a_pin_that_names_a_release_directory(tmp_path, capsys):
    old = tmp_path / "share/plane-mcp-cloud-v0.10.0"
    old.mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    local = project / "config/local.env"
    local.write_text(f"PLANE_TOOLCHAIN={old}\nPLANE_WORKSPACE=demo\nPLANE_ENABLED=false\n")
    # The old release is gone from the shim's point of view: it holds no toolchain.
    assert "invalid" in session(project / ".plane/plane.sh", project)
    capsys.readouterr()
    update(project)
    assert local.read_text() == "PLANE_WORKSPACE=demo\nPLANE_ENABLED=false\n"
    assert "PLANE_TOOLCHAIN removed" in capsys.readouterr().out
    assert "invalid" not in session(project / ".plane/plane.sh", project)


def test_update_removes_a_relative_release_pin_but_not_a_named_checkout(tmp_path):
    apply(tmp_path)
    local = tmp_path / "config/local.env"
    local.write_text("PLANE_TOOLCHAIN=../plane-mcp-stdio-v0.9.1\nPLANE_ENABLED=false\n")
    update(tmp_path)
    assert "plane-mcp" not in local.read_text()
    kept = "PLANE_TOOLCHAIN=../plane-toolchain\nPLANE_ENABLED=false\n"
    local.write_text(kept)
    update(tmp_path)
    assert local.read_text() == kept


def test_doctor_warns_when_a_newer_release_directory_is_present(tmp_path):
    share = tmp_path / "share"
    for version in ("0.9.1", "0.10.0"):
        (share / f"plane-mcp-cloud-v{version}/src/plane_toolchain").mkdir(parents=True)
        (share / f"plane-mcp-cloud-v{version}/src/plane_toolchain/session.py").write_text("")
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    env = {"PLANE_TOOLCHAIN": str(share / "plane-mcp-cloud-v0.9.1")}
    found = installer["local_findings"](project.resolve(), env, True)
    assert any(
        kind == "warning" and "v0.9.1" in text and "plane-mcp-cloud-v0.10.0" in text
        for kind, text in found
    )
    env = {"PLANE_TOOLCHAIN": str(share / "plane-mcp-cloud-v0.10.0")}
    found = installer["local_findings"](project.resolve(), env, True)
    assert not [text for _, text in found if "is present" in text]


def test_a_git_error_makes_the_shim_ignore_local_env(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    git(project, "init", "-q")
    shim = project / ".plane/plane.sh"
    assert "invalid" not in session(shim, project)
    # A git that fails with status 128, as for "dubious ownership", must not count as untracked.
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nexit 128\n")
    (fake / "git").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env.update(
        PATH=f"{fake}{os.pathsep}{env['PATH']}", HOME=str(tmp_path), XDG_DATA_HOME=str(tmp_path)
    )
    done = subprocess.run(  # noqa: S603 - fixed local shim
        [shutil.which("bash") or "bash", str(shim), "session"],
        env=env,
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "invalid" in json.loads(done.stdout)["systemMessage"]
