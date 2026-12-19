"""Offline Plane status shared by Codex and Claude startup hooks."""

import json
import os
from pathlib import Path

import pytest
from plane_toolchain import owner_gate
from plane_toolchain import session as plane_session


@pytest.mark.parametrize("enabled", ["true", "false"])
def test_local_switch_is_reported_without_executing_shell(tmp_path, enabled):
    local = tmp_path / "config/local.env"
    local.parent.mkdir()
    local.write_text(f"OTHER=$(touch should-not-exist)\nexport PLANE_ENABLED={enabled}\n")
    message = plane_session.status(tmp_path, {})
    assert ("enabled" if enabled == "true" else "disabled") in message
    assert "live connection not checked" in message
    assert not (tmp_path / "should-not-exist").exists()


def test_environment_override_and_invalid_value(tmp_path):
    assert "enabled" in plane_session.status(tmp_path, {"PLANE_ENABLED": "true"})
    assert "invalid" in plane_session.status(tmp_path, {"PLANE_ENABLED": "$(private)"})
    assert "private" not in plane_session.status(tmp_path, {"PLANE_ENABLED": "$(private)"})
    assert "disabled" in plane_session.status(tmp_path, {})


def test_legacy_env_precedence(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/defaults.env").write_text("PLANE_ENABLED=false\n")
    (tmp_path / ".env").write_text("PLANE_ENABLED=true\n")
    assert plane_session.switch(tmp_path, {}) == "enabled"
    (tmp_path / "config/local.env").write_text("PLANE_ENABLED=false\n")
    assert plane_session.switch(tmp_path, {}) == "disabled"


def test_connection_values_read_literally_with_environment_precedence(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text(
        "PLANE_MCP_URL=https://mcp.example.org/http/api-key/mcp # endpoint\n"
        "export PLANE_WORKSPACE='demo'\n"
        "PLANE_PROJECT=$(touch should-not-exist)\n"
        "PLANE_API_KEY=never-read-from-files\n"
    )
    values = plane_session.connection(tmp_path, {"PLANE_PROJECT": "from-env"})
    assert values == {
        "PLANE_MCP_URL": "https://mcp.example.org/http/api-key/mcp",
        "PLANE_WORKSPACE": "demo",
    }
    assert not (tmp_path / "should-not-exist").exists()


URL_LINE = "PLANE_MCP_URL=https://mcp.example.org/http/api-key/mcp\n"


def _url_from_env_file(tmp_path, monkeypatch, run, checkout=True):
    if checkout:
        (tmp_path / ".git").mkdir()
    (tmp_path / ".env").write_text(URL_LINE)
    monkeypatch.setattr(plane_session.subprocess, "run", run)
    return plane_session.literal(tmp_path, ("PLANE_MCP_URL",))


def _exit(code):
    def run(*args, **kwargs):
        return plane_session.subprocess.CompletedProcess(args, code, stdout="")

    return run


def test_git_error_exit_treats_file_as_tracked(tmp_path, monkeypatch):
    assert _url_from_env_file(tmp_path, monkeypatch, _exit(128)) == {}


def test_missing_git_inside_checkout_treats_file_as_tracked(tmp_path, monkeypatch):
    def run(*args, **kwargs):
        raise FileNotFoundError("git")

    assert _url_from_env_file(tmp_path, monkeypatch, run) == {}


def test_untracked_file_exit_1_still_supplies_url(tmp_path, monkeypatch):
    assert "PLANE_MCP_URL" in _url_from_env_file(tmp_path, monkeypatch, _exit(1))


def test_missing_git_outside_checkout_still_supplies_url(tmp_path, monkeypatch):
    def run(*args, **kwargs):
        raise FileNotFoundError("git")

    assert "PLANE_MCP_URL" in _url_from_env_file(tmp_path, monkeypatch, run, checkout=False)


def test_git_exit_0_treats_file_as_tracked(tmp_path, monkeypatch):
    assert _url_from_env_file(tmp_path, monkeypatch, _exit(0)) == {}


def test_git_file_marks_a_linked_worktree_checkout(tmp_path, monkeypatch):
    (tmp_path / ".git").write_text("gitdir: /elsewhere/worktrees/x\n")
    (tmp_path / ".env").write_text(URL_LINE)
    monkeypatch.setattr(plane_session.subprocess, "run", _exit(128))
    assert plane_session.literal(tmp_path, ("PLANE_MCP_URL",)) == {}


def test_ancestor_only_git_marks_config_local_env_tracked(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    root = tmp_path / "sub/proj"
    (root / "config").mkdir(parents=True)
    (root / "config/local.env").write_text(URL_LINE)
    monkeypatch.setattr(plane_session.subprocess, "run", _exit(128))
    assert plane_session.literal(root, ("PLANE_MCP_URL",)) == {}


def test_relative_root_finds_a_checkout_above_cwd(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    root = tmp_path / "sub/proj"
    root.mkdir(parents=True)
    (root / ".env").write_text(URL_LINE)
    monkeypatch.chdir(root)
    monkeypatch.setattr(plane_session.subprocess, "run", _exit(128))
    assert plane_session.literal(Path("."), ("PLANE_MCP_URL",)) == {}


def test_symlinked_directory_is_resolved_to_its_checkout(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".env").write_text(URL_LINE)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "link").symlink_to(repo)
    monkeypatch.setattr(plane_session.subprocess, "run", _exit(128))
    assert plane_session.literal(outside / "link", ("PLANE_MCP_URL",)) == {}


def test_symlinked_file_is_tracked_without_asking_git(tmp_path, monkeypatch):
    (tmp_path / "committed.env").write_text(URL_LINE)
    (tmp_path / ".env").symlink_to(tmp_path / "committed.env")

    def run(*args, **kwargs):
        raise AssertionError("git must not be asked about a symlink")

    monkeypatch.setattr(plane_session.subprocess, "run", run)
    assert plane_session.tracked(tmp_path / ".env") is True


def test_git_is_run_in_the_file_directory_with_error_unmatch(tmp_path, monkeypatch):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return plane_session.subprocess.CompletedProcess(argv, 1, stdout="")

    (tmp_path / ".env").write_text(URL_LINE)
    monkeypatch.setattr(plane_session.subprocess, "run", run)
    assert plane_session.tracked(tmp_path / ".env") is False
    argv, kwargs = calls[0]
    assert "--error-unmatch" in argv
    assert kwargs["cwd"] == (tmp_path / ".env").resolve().parent


def _real_git(repo, *args):
    import subprocess

    return subprocess.run(  # noqa: S603 - fixed local git fixture
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],  # noqa: S607
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull},
    )


@pytest.fixture
def real_repo(tmp_path):
    import shutil

    if not shutil.which("git"):
        pytest.skip("git unavailable")
    _real_git(tmp_path, "init", "-q", ".")
    return tmp_path


def test_real_git_committed_env_does_not_supply_url(real_repo):
    (real_repo / ".gitignore").write_text(".env\n")
    (real_repo / ".env").write_text(URL_LINE)
    _real_git(real_repo, "add", "-f", ".env")
    _real_git(real_repo, "commit", "-q", "-m", "x")
    assert plane_session.literal(real_repo, ("PLANE_MCP_URL",)) == {}


def test_real_git_ignored_env_supplies_url(real_repo):
    (real_repo / ".gitignore").write_text(".env\n")
    (real_repo / ".env").write_text(URL_LINE)
    assert "PLANE_MCP_URL" in plane_session.literal(real_repo, ("PLANE_MCP_URL",))


def test_real_git_symlink_to_committed_file_does_not_supply_url(real_repo):
    (real_repo / "committed.env").write_text(URL_LINE)
    _real_git(real_repo, "add", "committed.env")
    _real_git(real_repo, "commit", "-q", "-m", "x")
    (real_repo / ".env").symlink_to(real_repo / "committed.env")
    assert plane_session.literal(real_repo, ("PLANE_MCP_URL",)) == {}


def test_real_git_case_variant_of_a_committed_file_does_not_supply_url(real_repo):
    (real_repo / ".Env").write_text(URL_LINE)
    if not (real_repo / ".env").exists():
        pytest.skip("case-sensitive filesystem")
    _real_git(real_repo, "add", "-f", ".Env")
    _real_git(real_repo, "commit", "-q", "-m", "x")
    assert plane_session.literal(real_repo, ("PLANE_MCP_URL",)) == {}


@pytest.mark.parametrize("rel", ["config", ".plane"])
@pytest.mark.parametrize("inside", [True, False])
@pytest.mark.parametrize("committed", [True, False])
def test_real_git_linked_directory_supplies_no_url_and_no_owner_switch(
    tmp_path, rel, inside, committed
):
    """The file behind a linked directory looks untracked, so the directory itself is checked."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _real_git(repo, "init", "-q", ".")
    target = (repo if inside else tmp_path) / "elsewhere"
    target.mkdir()
    (target / "local.env").write_text(URL_LINE + "PLANE_AGENT_CONFIG_WRITES=true\n")
    (target / "plane.sh").write_text("")  # marks an installed project when rel is .plane
    (repo / rel).symlink_to(target)
    if committed:
        _real_git(repo, "add", rel)
        _real_git(repo, "commit", "-q", "-m", "x")
    assert plane_session.connection(repo, {}) == {}
    assert not owner_gate.enabled(repo)


def test_real_git_linked_main_directory_supplies_no_url_to_a_worktree(tmp_path):
    repo, tree = tmp_path / "repo", tmp_path / "tree"
    repo.mkdir()
    _real_git(repo, "init", "-q", ".")
    _real_git(repo, "commit", "-q", "--allow-empty", "-m", "x")
    _real_git(repo, "worktree", "add", "-q", str(tree))
    (repo / "elsewhere").mkdir()
    local = repo / "elsewhere/local.env"
    local.write_text(URL_LINE + "PLANE_AGENT_CONFIG_WRITES=true\n")
    (repo / "config").symlink_to(repo / "elsewhere")
    assert plane_session.connection(tree, {}) == {}
    assert not owner_gate.enabled(tree)
    (repo / "config").unlink()
    (repo / "elsewhere").rename(repo / "config")
    assert "PLANE_MCP_URL" in plane_session.connection(tree, {})
    assert owner_gate.enabled(tree)


def test_real_git_checkout_reached_through_a_link_still_supplies_values(real_repo, tmp_path):
    (real_repo / "config").mkdir()
    (real_repo / "config/local.env").write_text(URL_LINE + "PLANE_AGENT_CONFIG_WRITES=true\n")
    link = tmp_path / "link"
    link.symlink_to(real_repo)
    assert "PLANE_MCP_URL" in plane_session.connection(link, {})
    assert owner_gate.enabled(link)


def test_real_git_tracked_or_linked_file_does_not_turn_on_the_owner_switch(real_repo):
    (real_repo / "config").mkdir()
    local = real_repo / "config/local.env"
    local.write_text("PLANE_AGENT_CONFIG_WRITES=true\n")
    assert owner_gate.enabled(real_repo)
    _real_git(real_repo, "add", "-f", "config/local.env")
    assert not owner_gate.enabled(real_repo)
    _real_git(real_repo, "rm", "-q", "--cached", "config/local.env")
    local.rename(real_repo / "real.env")
    local.symlink_to(real_repo / "real.env")
    assert not owner_gate.enabled(real_repo)


def test_both_clients_register_same_startup_hook():
    root = Path(__file__).resolve().parents[1]
    for path in (root / ".codex/hooks.json", root / ".claude/settings.json"):
        hooks = json.loads(path.read_text())["hooks"]["SessionStart"]
        assert any("session.py" in entry["command"] for group in hooks for entry in group["hooks"])


def test_zsh_prompt_updates_and_restores_without_global_changes(tmp_path):
    import os
    import shutil
    import subprocess

    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh unavailable")
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "src/plane_toolchain").mkdir(parents=True)
    shutil.copyfile(
        root / "src/plane_toolchain/session.py", tmp_path / "src/plane_toolchain/session.py"
    )
    (tmp_path / "config").mkdir()
    env = {k: v for k, v in os.environ.items() if k != "PLANE_ENABLED"}
    env.update(
        MISE_PROJECT_ROOT=str(tmp_path), PROMPT_SCRIPT=str(root / "scripts/plane-prompt.zsh")
    )
    result = subprocess.run(  # noqa: S603 - fixed local shell fixture
        [
            zsh,
            "-f",
            "-c",
            """
PS1='original> '
source "$PROMPT_SCRIPT" "$MISE_PROJECT_ROOT"
_plane_toolchain_prompt
[[ $PS1 == '[Plane:disabled] original> ' ]] || exit 1
print 'PLANE_ENABLED=true' > "$MISE_PROJECT_ROOT/config/local.env"
_plane_toolchain_prompt
[[ $PS1 == '[Plane:enabled] original> ' ]] || exit 2
source "$PROMPT_SCRIPT" "$MISE_PROJECT_ROOT"
_plane_toolchain_prompt
[[ $PS1 == '[Plane:enabled] original> ' ]] || exit 3
_plane_toolchain_prompt_remove
[[ $PS1 == 'original> ' ]] || exit 4
[[ ${precmd_functions[(Ie)_plane_toolchain_prompt]} == 0 ]] || exit 5
""",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_zsh_prompt_runs_python_only_when_the_inputs_change(tmp_path):
    import os
    import shutil
    import subprocess

    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh unavailable")
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "src/plane_toolchain").mkdir(parents=True)
    shutil.copyfile(
        root / "src/plane_toolchain/session.py", tmp_path / "src/plane_toolchain/session.py"
    )
    (tmp_path / "config").mkdir()
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    real = shutil.which("python3")
    (stubs / "python3").write_text(f'#!/bin/sh\necho x >> "$COUNT"\nexec "{real}" "$@"\n')
    (stubs / "python3").chmod(0o755)
    count = tmp_path / "count"
    env = {k: v for k, v in os.environ.items() if k != "PLANE_ENABLED"}
    env.update(
        COUNT=str(count),
        PATH=f"{stubs}:{os.environ['PATH']}",
        MISE_PROJECT_ROOT=str(tmp_path),
        PROMPT_SCRIPT=str(root / "scripts/plane-prompt.zsh"),
    )
    result = subprocess.run(  # noqa: S603 - fixed local shell fixture
        [
            zsh,
            "-f",
            "-c",
            """
PS1='original> '
source "$PROMPT_SCRIPT" "$MISE_PROJECT_ROOT"
_plane_toolchain_prompt
_plane_toolchain_prompt
_plane_toolchain_prompt
[[ $PS1 == '[Plane:disabled] original> ' ]] || exit 1
[[ $(wc -l < "$COUNT") -eq 1 ]] || exit 2
print 'PLANE_ENABLED=true' > "$MISE_PROJECT_ROOT/config/local.env"
_plane_toolchain_prompt
[[ $PS1 == '[Plane:enabled] original> ' ]] || exit 3
_plane_toolchain_prompt
[[ $(wc -l < "$COUNT") -eq 2 ]] || exit 4
export PLANE_ENABLED=false
_plane_toolchain_prompt
[[ $PS1 == '[Plane:disabled] original> ' ]] || exit 5
[[ $(wc -l < "$COUNT") -eq 3 ]] || exit 6
""",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (result.returncode, result.stderr)


def test_unreadable_file_reports_invalid_not_traceback(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_bytes(b"PLANE_ENABLED=\xff\xfe\n")
    assert plane_session.switch(tmp_path, {}) == "invalid"
    assert "invalid" in plane_session.status(tmp_path, {})
    assert plane_session.connection(tmp_path, {}) == {}


def test_unreadable_file_by_permission_reports_invalid(tmp_path):
    (tmp_path / "config").mkdir()
    local = tmp_path / "config/local.env"
    local.write_text("PLANE_ENABLED=true\n")
    local.chmod(0)
    try:
        if os.access(local, os.R_OK):
            pytest.skip("chmod 0 has no effect (running as root)")
        assert plane_session.switch(tmp_path, {}) == "invalid"
        assert plane_session.connection(tmp_path, {}) == {}
    finally:
        local.chmod(0o600)
