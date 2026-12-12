"""The shim's doctor and skills subcommands find conflicts and keep the receipt exact."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert, update = installer["apply"], installer["revert"], installer["update"]
doctor, skills = installer["doctor"], installer["skills"]
CLAUDE_SKILL, AGENTS_SKILL = [p for p in installer["SKILL_PATHS"] if p.endswith("/SKILL.md")]
SELFHOSTED_URL = "https://plane-mcp.example.test/http/mcp"
OLD_SKILL = ROOT / "tests/fixtures/plane-tasks-SKILL.md.v7"


def snapshot(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def drop_kept(path):
    """Delete what revert leaves in config/ while the values file exists."""
    (path / "config/local.env").unlink()
    (path / "config/.gitignore").unlink(missing_ok=True)
    if (path / "config").is_dir() and not any((path / "config").iterdir()):
        (path / "config").rmdir()


@pytest.fixture
def project(tmp_path):
    target = tmp_path / "project"
    target.mkdir()
    (target / "README.md").write_text("hello\n")
    original = snapshot(target)
    apply(target, {"PLANE_WORKSPACE": "w", "PLANE_PROJECT": "p"})
    return target, original


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


def run_doctor(target, home, capsys, env=None, fix=False, keep_info=False):
    """Run doctor with the test's data directory in its environment. The toolchain line that
    doctor prints is dropped from the output unless keep_info is set."""
    capsys.readouterr()
    env = {"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"], **(env or {})}
    code = doctor(target, fix=fix, env=env, home=home)
    out = capsys.readouterr().out
    if not keep_info:
        out = "".join(
            line for line in out.splitlines(keepends=True) if not line.startswith("info: ")
        )
    return code, out


def test_clean_install_has_no_findings(project, home, capsys):
    target, _ = project
    code, out = run_doctor(target, home, capsys)
    assert code == 0
    assert out == "No conflicting Plane configuration found.\n"


def test_no_installation_is_a_problem(tmp_path, home, capsys):
    code, out = run_doctor(tmp_path, home, capsys)
    assert code == 1
    assert "No Plane installation found; run apply." in out


def test_interrupted_installation_is_named(project, home, capsys):
    target, _ = project
    receipt = target / ".plane/install.json"
    receipt.write_text(json.dumps({**json.loads(receipt.read_text()), "pending": True}))
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert "Installation was interrupted; run apply again to finish it" in out


def test_edited_and_removed_files_are_named(project, home, capsys):
    target, _ = project
    (target / CLAUDE_SKILL).write_text("edited\n")
    (target / AGENTS_SKILL).unlink()
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert f"{CLAUDE_SKILL}: changed since installation; revert refuses" in out
    assert f"{AGENTS_SKILL}: removed since installation" in out


def test_legacy_local_env_is_reported_and_fixed_only_when_redundant(project, home, capsys):
    target, _ = project
    legacy = target / ".plane/local.env"
    legacy.write_text("PLANE_WORKSPACE=other\n")
    code, out = run_doctor(target, home, capsys, fix=True)
    assert code == 1
    assert "sets PLANE_WORKSPACE differently" in out
    assert legacy.exists()
    legacy.write_text("PLANE_WORKSPACE=w\n")
    code, out = run_doctor(target, home, capsys, fix=True)
    assert code == 0
    assert "Removed .plane/local.env" in out
    assert not legacy.exists()


def test_plaintext_key_is_reported_without_its_value(project, home, capsys):
    target, _ = project
    with (target / "config/local.env").open("a") as file:
        file.write("PLANE_API_KEY=plane_api_secretvalue\n")
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert "config/local.env holds a plaintext PLANE_API_KEY" in out
    assert "secretvalue" not in out


def test_environment_override_is_a_warning(project, home, capsys):
    target, _ = project
    code, out = run_doctor(target, home, capsys, env={"PLANE_WORKSPACE": "other"})
    assert code == 0
    assert "warning: PLANE_WORKSPACE is set in the environment" in out
    assert "other" not in out.replace("overrides", "")


def test_missing_toolchain_is_a_problem(project, home, capsys):
    target, _ = project
    code, out = run_doctor(target, home, capsys, env={"PLANE_TOOLCHAIN": "/nowhere"})
    assert code == 1
    assert "PLANE_TOOLCHAIN does not name a plane-toolchain checkout: /nowhere" in out


def test_second_project_server_and_disabled_plane_are_problems(project, home, capsys):
    target, _ = project
    mcp = json.loads((target / ".mcp.json").read_text())
    mcp["mcpServers"]["plane-cloud"] = {"type": "http", "url": "https://mcp.plane.so/http/mcp"}
    mcp["mcpServers"]["other"] = {"command": "true"}
    (target / ".mcp.json").write_text(json.dumps(mcp))
    (target / ".claude/settings.local.json").write_text(
        json.dumps({"disabledMcpjsonServers": ["plane"]})
    )
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert ".mcp.json: server 'plane-cloud' is a second Plane server" in out
    assert "'other'" not in out
    assert ".claude/settings.local.json: disabledMcpjsonServers turns off" in out


def test_user_level_servers_and_skills_are_reported_not_changed(project, home, capsys):
    target, _ = project
    claude = {
        "mcpServers": {"plane": {"type": "http", "url": "https://mcp.plane.so/http/mcp"}},
        "projects": {
            str(target): {
                "mcpServers": {"plane": {"command": "x"}},
                "disabledMcpjsonServers": ["plane"],
            }
        },
    }
    (home / ".claude.json").write_text(json.dumps(claude))
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text('[mcp_servers.tasks]\ncommand = ".plane/plane.sh"\n')
    (home / ".agents/skills/plane-tasks").mkdir(parents=True)
    (home / ".agents/skills/plane-tasks/SKILL.md").write_text("x\n")
    before = snapshot(home)
    code, out = run_doctor(target, home, capsys, fix=True)
    assert code == 1
    assert "claude mcp remove plane -s user" in out
    assert "problem: Claude Code local-scope server 'plane' replaces" in out
    assert "claude mcp reset-project-choices" in out
    assert "codex mcp remove tasks" in out
    assert "User-level skill" in out
    assert snapshot(home) == before


def test_codex_home_and_claude_config_dir_are_honoured(project, home, capsys, tmp_path):
    target, _ = project
    codex, claude = tmp_path / "codex", tmp_path / "claude"
    (codex / "skills/plane-x").mkdir(parents=True)
    (codex / "skills/plane-x/SKILL.md").write_text("x\n")
    claude.mkdir()
    (claude / ".claude.json").write_text(json.dumps({"mcpServers": {"plane": {}}}))
    env = {"CODEX_HOME": str(codex), "CLAUDE_CONFIG_DIR": str(claude)}
    code, out = run_doctor(target, home, capsys, env=env)
    assert code == 0
    assert "plane-x" in out
    assert "user-scope server 'plane'" in out


def test_other_platform_skill_is_a_problem(project, home, capsys):
    target, _ = project
    stray = target / ".agents/skills/plane-tasks-selfhosted/SKILL.md"
    stray.parent.mkdir(parents=True)
    stray.write_text("x\n")
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert "skill for the other platform" in out


def test_outdated_skill_is_a_problem_that_fix_updates(project, home, capsys):
    target, _ = project
    (target / CLAUDE_SKILL).write_text(OLD_SKILL.read_text())
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert f"{CLAUDE_SKILL}: skill is not the current version. Run update" in out
    code, out = run_doctor(target, home, capsys, fix=True)
    assert code == 0
    assert f"Updated {CLAUDE_SKILL}" in out
    assert (target / CLAUDE_SKILL).read_text() == installer["SKILL"]


def test_skills_uninstall_install_update_and_exact_revert(project, capsys):
    target, original = project
    skills(target, "uninstall")
    assert not (target / CLAUDE_SKILL).exists()
    assert not (target / AGENTS_SKILL).exists()
    receipt = json.loads((target / ".plane/install.json").read_text())
    assert receipt["skills"] == "uninstalled"
    assert CLAUDE_SKILL not in receipt["entries"]
    capsys.readouterr()
    skills(target, "uninstall")
    assert "nothing changed" in capsys.readouterr().out
    update(target)
    assert not (target / CLAUDE_SKILL).exists()  # update honours the choice
    skills(target, "install")
    assert (target / CLAUDE_SKILL).read_text() == installer["SKILL"]
    assert "skills" not in json.loads((target / ".plane/install.json").read_text())
    capsys.readouterr()
    skills(target, "install")
    skills(target, "update")
    out = capsys.readouterr().out
    assert "already installed" in out
    assert "already up to date" in out
    revert(target)
    drop_kept(target)
    assert snapshot(target) == original


def test_revert_after_uninstall_is_exact(project):
    target, original = project
    skills(target, "uninstall")
    revert(target)
    drop_kept(target)
    assert snapshot(target) == original


def test_uninstall_keeps_an_edited_copy(project, capsys):
    target, _ = project
    (target / CLAUDE_SKILL).write_text("mine\n")
    capsys.readouterr()
    skills(target, "uninstall")
    out = capsys.readouterr().out
    assert f"{CLAUDE_SKILL}: changed since installation; left in place." in out
    assert (target / CLAUDE_SKILL).read_text() == "mine\n"
    assert not (target / AGENTS_SKILL).exists()
    assert CLAUDE_SKILL in json.loads((target / ".plane/install.json").read_text())["entries"]


def test_install_restores_a_removed_recorded_copy(project):
    target, _ = project
    (target / CLAUDE_SKILL).unlink()
    skills(target, "install")
    assert (target / CLAUDE_SKILL).read_text() == installer["SKILL"]


def test_install_never_overwrites_an_unrecorded_copy(project, capsys):
    target, _ = project
    skills(target, "uninstall")
    (target / CLAUDE_SKILL).parent.mkdir(parents=True, exist_ok=True)
    (target / CLAUDE_SKILL).write_text("mine\n")
    capsys.readouterr()
    skills(target, "install")
    assert f"{CLAUDE_SKILL}: exists but is not recorded; left unchanged." in capsys.readouterr().out
    assert (target / CLAUDE_SKILL).read_text() == "mine\n"


def test_update_refreshes_an_earlier_skill_version(project, capsys):
    target, _ = project
    (target / CLAUDE_SKILL).write_text(OLD_SKILL.read_text())
    capsys.readouterr()
    skills(target, "update")
    assert f"Updated {CLAUDE_SKILL}" in capsys.readouterr().out
    assert (target / CLAUDE_SKILL).read_text() == installer["SKILL"]


def test_selfhosted_skills_use_the_selfhosted_skill(tmp_path):
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"plane": {"type": "http", "url": SELFHOSTED_URL}}})
    )
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex/config.toml").write_text(f'[mcp_servers.plane]\nurl = "{SELFHOSTED_URL}"\n')
    apply(tmp_path, platform="selfhosted")
    paths = installer["SELFHOSTED_SKILL_PATHS"]
    skills(tmp_path, "uninstall")
    assert not any((tmp_path / rel).exists() for rel in paths)
    skills(tmp_path, "install")
    assert all((tmp_path / rel).read_text() == installer["SELFHOSTED_SKILL"] for rel in paths)
    assert not (tmp_path / CLAUDE_SKILL).exists()


def test_skills_refuse_without_a_receipt(tmp_path):
    with pytest.raises(ValueError, match="No installation receipt"):
        skills(tmp_path, "install")


def test_shim_dispatches_doctor_and_skills(project, home):
    target, _ = project
    env = {
        "HOME": str(home),
        "PATH": os.environ["PATH"],
        "XDG_DATA_HOME": os.environ["XDG_DATA_HOME"],
    }
    shim = str(target / ".plane/plane.sh")

    def run(*argv):
        return subprocess.run(  # noqa: S603 - fixed local shim
            ["bash", shim, *argv],  # noqa: S607
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    result = run("doctor")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No conflicting Plane configuration found." in result.stdout
    result = run("skills", "uninstall")
    assert result.returncode == 0, result.stderr
    assert not (target / CLAUDE_SKILL).exists()
    for argv in (["doctor", "--force"], ["skills"], ["skills", "install", "x"]):
        result = run(*argv)
        assert result.returncode == 2
        assert "Usage: .plane/plane.sh doctor [--fix]" in result.stderr


def test_shim_dispatches_skills_install_force(project, home):
    target, _ = project
    env = {
        "HOME": str(home),
        "PATH": os.environ["PATH"],
        "XDG_DATA_HOME": os.environ["XDG_DATA_HOME"],
    }
    shim = str(target / ".plane/plane.sh")
    path = target / CLAUDE_SKILL
    subprocess.run(  # noqa: S603 - fixed local shim
        ["bash", shim, "skills", "uninstall"],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("mine\n")
    result = subprocess.run(  # noqa: S603 - fixed local shim
        ["bash", shim, "skills", "install", "--force"],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert path.read_text() != "mine\n"


def test_skills_rejects_an_unknown_action(project):
    target, _ = project
    with pytest.raises(ValueError, match="install, uninstall or update"):
        skills(target, "upgrade")


def test_skills_update_names_missing_edited_and_stray_copies(project, capsys):
    target, _ = project
    (target / CLAUDE_SKILL).unlink()
    (target / AGENTS_SKILL).write_text("mine\n")
    stray = target / installer["SELFHOSTED_SKILL_PATHS"][0]
    stray.parent.mkdir(parents=True)
    stray.write_text("other\n")
    capsys.readouterr()
    skills(target, "update")
    out = capsys.readouterr().out
    assert f"{CLAUDE_SKILL}: missing; run skills install to restore it." in out
    assert f"{AGENTS_SKILL}: {installer['UPDATE_HINT']}" in out
    assert "skill for the other platform also loads here" in out
    assert "already up to date" in out


def test_skills_update_without_a_skill_says_so(project, capsys):
    target, _ = project
    skills(target, "uninstall")
    capsys.readouterr()
    skills(target, "update")
    assert "run skills install to add it" in capsys.readouterr().out


def test_shim_without_receipt_is_a_problem(tmp_path, home, capsys):
    (tmp_path / ".plane").mkdir()
    (tmp_path / ".plane/plane.sh").write_text("#!/bin/sh\n")
    code, out = run_doctor(tmp_path, home, capsys)
    assert code == 1
    assert ".plane/plane.sh exists without .plane/install.json" in out


def test_unusable_skill_layout_is_a_problem(project, home, capsys, tmp_path):
    target, _ = project
    skills(target, "uninstall")
    (tmp_path / "elsewhere").mkdir()
    (target / ".claude/skills").rmdir()
    (target / ".claude/skills").symlink_to(tmp_path / "elsewhere")
    code, out = run_doctor(target, home, capsys)
    assert code == 0  # after uninstall the layout is not checked
    receipt = target / ".plane/install.json"
    data = json.loads(receipt.read_text())
    data.pop("skills")
    receipt.write_text(json.dumps(data))
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert "problem: " in out


def test_redundant_legacy_file_is_reported_without_fix(project, home, capsys):
    target, _ = project
    (target / ".plane/local.env").write_text("PLANE_WORKSPACE=w\n")
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert "adds nothing. Delete it, or run doctor --fix." in out


def test_missing_local_env_is_a_problem(project, home, capsys):
    target, _ = project
    (target / "config/local.env").unlink()
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert "config/local.env is missing." in out


def test_unparseable_files_are_named_or_skipped(project, home, capsys):
    target, _ = project
    (target / ".grok/config.toml").write_text("not = = toml\n")
    (target / ".claude/settings.local.json").write_text("{")
    (home / ".claude.json").write_text("{")
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text("= nope\n")
    code, out = run_doctor(target, home, capsys)
    assert code == 1
    assert ".grok/config.toml: cannot be parsed, so its servers were not checked." in out


def test_second_local_scope_server_is_a_warning(project, home, capsys):
    target, _ = project
    servers = {"tasks": {"url": "https://mcp.plane.so/x"}}
    projects = {str(target.resolve()): {"mcpServers": servers}}
    (home / ".claude.json").write_text(json.dumps({"projects": projects}))
    code, out = run_doctor(target, home, capsys)
    assert code == 0
    assert "local-scope server 'tasks' is a second Plane server" in out


def test_fix_tolerates_an_invalid_receipt(project, home, capsys):
    target, _ = project
    (target / ".plane/install.json").write_text(json.dumps({"version": 2}))
    code, out = run_doctor(target, home, capsys, fix=True)
    assert code == 1
    assert "Invalid installation receipt" in out


def test_linked_worktree_reads_the_main_checkout_values(tmp_path, home, capsys):
    main = tmp_path / "main"
    main.mkdir()
    base = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test"]

    def git(*argv):
        subprocess.run([*base, *argv], cwd=main, check=True, capture_output=True)  # noqa: S603

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "init")
    git("worktree", "add", "-q", str(tmp_path / "wt"))
    (main / "config").mkdir()
    (main / "config/local.env").write_text("PLANE_WORKSPACE=shared\n")
    wt = tmp_path / "wt"
    apply(wt, {"PLANE_PROJECT": "p"})
    (wt / "config/local.env").write_text(f"PLANE_TOOLCHAIN={ROOT}\nPLANE_PROJECT=p\n")
    code, out = run_doctor(wt, home, capsys, env={"PLANE_WORKSPACE": "mine"})
    assert code == 0
    assert "PLANE_WORKSPACE is set in the environment" in out


def test_main_dispatches_doctor_and_skills(project, monkeypatch, home):
    target, _ = project
    monkeypatch.setenv("HOME", str(home))
    for name in ("PLANE_TOOLCHAIN", "PLANE_WORKSPACE", "PLANE_PROJECT", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    main = installer["main"]
    with pytest.raises(SystemExit) as exit_:
        main(["doctor", str(target)])
    assert exit_.value.code == 0
    main(["skills-uninstall", str(target)])
    assert not (target / CLAUDE_SKILL).exists()
