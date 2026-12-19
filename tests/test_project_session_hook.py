"""The SessionStart hook finds the launcher of the project it was installed in (PTC-436)."""

import json
import os
import shutil
import subprocess

import pytest
from support_installer import load_installer

installer = load_installer()
apply, revert, update = (installer[n] for n in ("apply", "revert", "update"))
HOOKS = (".claude/settings.json", ".codex/hooks.json")
OLD_COMMAND = (
    'f="$(git rev-parse --show-toplevel)/.plane/plane.sh"; [ ! -f "$f" ] || bash "$f" session'
)

pytestmark = pytest.mark.skipif(
    not (shutil.which("bash") and shutil.which("git")), reason="bash or git unavailable"
)


def command(project, rel=HOOKS[0]):
    return json.loads((project / rel).read_text())["hooks"]["SessionStart"][0]["hooks"][0][
        "command"
    ]


def run_hook(text, cwd):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "GIT_"))}
    done = subprocess.run(  # noqa: S603 - the hook text the installer wrote
        ["sh", "-c", text],  # noqa: S607
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def launcher(directory, name):
    (directory / ".plane").mkdir(parents=True)
    (directory / ".plane/plane.sh").write_text(f'echo "{name} $1"\n')


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "outer/my repo"
    (path / "app/src").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)  # noqa: S603, S607
    return path


@pytest.fixture
def hook(tmp_path):
    project = tmp_path / "installed"
    project.mkdir()
    apply(project, {"PLANE_WORKSPACE": "demo"})
    return command(project)


def test_hook_runs_a_subdirectory_installation(repo, hook):
    launcher(repo / "app", "app")
    assert run_hook(hook, repo / "app") == "app session\n"
    assert run_hook(hook, repo / "app/src") == "app session\n"
    assert run_hook(hook, repo) == ""


def test_hook_prefers_the_nearest_installation_and_still_finds_the_root(repo, hook):
    launcher(repo, "root")
    assert run_hook(hook, repo / "app/src") == "root session\n"
    launcher(repo / "app", "app")
    assert run_hook(hook, repo / "app/src") == "app session\n"


def test_hook_never_runs_a_launcher_outside_the_repository(repo, hook):
    launcher(repo.parent, "outside")
    assert run_hook(hook, repo / "app/src") == ""


def test_hook_outside_git_looks_only_in_the_current_directory(tmp_path, hook):
    launcher(tmp_path / "plain", "plain")
    (tmp_path / "plain/sub").mkdir()
    assert run_hook(hook, tmp_path / "plain") == "plain session\n"
    assert run_hook(hook, tmp_path / "plain/sub") == ""


@pytest.fixture
def old_install(tmp_path):
    project = tmp_path / "old"
    project.mkdir()
    apply(project, {"PLANE_WORKSPACE": "demo"})
    for rel in HOOKS:
        data = json.loads((project / rel).read_text())
        data["hooks"]["SessionStart"][0]["hooks"][0]["command"] = OLD_COMMAND
        data["mine"] = True
        (project / rel).write_text(json.dumps(data, indent=2) + "\n")
    return project


def test_update_replaces_the_earlier_hook_and_keeps_other_settings(old_install, hook, capsys):
    apply(old_install)
    assert "SessionStart hook" in capsys.readouterr().out
    update(old_install)
    for rel in HOOKS:
        assert command(old_install, rel) == hook
        assert json.loads((old_install / rel).read_text())["mine"] is True
    assert json.loads((old_install / HOOKS[0]).read_text())["enabledMcpjsonServers"] == ["plane"]


def test_revert_removes_the_earlier_hook(old_install):
    revert(old_install)
    for rel in HOOKS:
        assert json.loads((old_install / rel).read_text()) == {"mine": True}


def test_update_leaves_an_edited_hook_alone(old_install, capsys):
    path = old_install / HOOKS[0]
    path.write_text(path.read_text().replace("session", "session --mine"))
    before = path.read_text()
    update(old_install)
    assert path.read_text() == before
    assert f"{HOOKS[0]}: left unchanged" in capsys.readouterr().out
