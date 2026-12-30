"""Project installer adds Plane integration without overwriting another project's work."""

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import pytest
from support_installer import load_installer
from plane_toolchain import session as plane_session
from plane_toolchain.config import set_enabled
from plane_toolchain.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert = installer["apply"], installer["revert"]


def drop_local(path):
    """Delete the ignored values file, so revert may also remove the ignore rules."""
    (path / "config/local.env").unlink()


def drop_kept(path):
    """Delete what revert leaves in config/ while the values file exists: it and its ignore rules."""
    (path / "config/local.env").unlink()
    (path / "config/.gitignore").unlink(missing_ok=True)
    if not any((path / "config").iterdir()):
        (path / "config").rmdir()


def snapshot(path):
    return {str(p.relative_to(path)): p.read_text() for p in sorted(path.rglob("*")) if p.is_file()}


def test_fresh_install_idempotent_and_clean_revert(tmp_path):
    apply(tmp_path, {"PLANE_WORKSPACE": "demo"})
    apply(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert mcp["mcpServers"]["plane"] == {"command": "bash", "args": [".plane/plane.sh", "mcp"]}
    codex = tomllib.loads((tmp_path / ".codex/config.toml").read_text())
    assert codex["mcp_servers"]["plane"] == {
        "command": "bash",
        "args": [".plane/plane.sh", "mcp"],
        "env_vars": [
            "PLANE_API_KEY",
            "PLANE_TOOLCHAIN",
            "SOPS_AGE_KEY",
            "SOPS_AGE_KEY_FILE",
            "XDG_CONFIG_HOME",
        ],
    }
    for rel in (".claude/settings.json", ".codex/hooks.json"):
        hooks = json.loads((tmp_path / rel).read_text())["hooks"]["SessionStart"]
        assert "plane.sh" in hooks[0]["hooks"][0]["command"]
    assert "authoritative" in (tmp_path / "AGENTS.md").read_text()
    assert (tmp_path / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert os.access(tmp_path / ".plane/plane.sh", os.X_OK)
    local = tmp_path / "config/local.env"
    assert local.stat().st_mode & 0o777 == 0o600
    # A new install pins no toolchain: the shim finds the deployed copy at run time (PTC-247).
    assert "PLANE_TOOLCHAIN" not in local.read_text()
    assert "PLANE_WORKSPACE=demo" in local.read_text()
    assert "local.env" in (tmp_path / "config/.gitignore").read_text()
    assert not (tmp_path / ".plane/local.env").exists()

    revert(tmp_path)
    # Ignored local values stay, with the .gitignore that keeps them out of commits.
    assert sorted(p.name for p in (tmp_path / "config").iterdir()) == [".gitignore", "local.env"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config"]
    local.unlink()
    apply(tmp_path)
    local.unlink()
    revert(tmp_path)
    assert not list(tmp_path.iterdir())


def test_existing_project_files_preserved_and_restored(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".codex").mkdir()
    files = {
        "AGENTS.md": "# Rules\n\nKeep tests green.\n",
        "CLAUDE.md": "@AGENTS.md\n",
        ".mcp.json": json.dumps({"mcpServers": {"other": {"command": "x"}}}, indent=2) + "\n",
        ".claude/settings.json": json.dumps(
            {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "y"}]}]}},
            indent=2,
        )
        + "\n",
        ".codex/config.toml": 'model = "m"\n',
    }
    for rel, text in files.items():
        (tmp_path / rel).write_text(text)
    apply(tmp_path)
    assert (tmp_path / "AGENTS.md").read_text().startswith(files["AGENTS.md"].rstrip() + "\n\n")
    assert (tmp_path / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert set(json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]) == {
        "other",
        "plane",
    }
    assert tomllib.loads((tmp_path / ".codex/config.toml").read_text())["model"] == "m"
    drop_local(tmp_path)
    revert(tmp_path)
    assert snapshot(tmp_path) == files


def test_claude_md_without_include_gets_block(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# Claude\n")
    apply(tmp_path)
    assert "plane-toolchain:begin" in (tmp_path / "CLAUDE.md").read_text()
    drop_local(tmp_path)
    revert(tmp_path)
    assert snapshot(tmp_path) == {"CLAUDE.md": "# Claude\n"}


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        (".mcp.json", '{"mcpServers": {"plane": {"command": "mine"}}}'),
        (".codex/config.toml", '[mcp_servers.plane]\ncommand = "mine"\n'),
        ("AGENTS.md", "<!-- plane-toolchain:begin -->\n"),
        (".plane/plane.sh", "mine"),
        (".mcp.json", "[]"),
    ],
)
def test_conflicts_refused_without_writing(tmp_path, rel, text):
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(text)
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match=rel.replace(".", r"\.")):
        apply(tmp_path)
    assert snapshot(tmp_path) == before


def test_invalid_seed_value_refused_before_writing(tmp_path):
    with pytest.raises(ValueError, match="PLANE_WORKSPACE"):
        apply(tmp_path, {"PLANE_WORKSPACE": "demo $(x)"})
    assert not list(tmp_path.iterdir())


def test_edited_installation_never_reverted_or_reapplied(tmp_path):
    apply(tmp_path)
    agents = tmp_path / "AGENTS.md"
    agents.write_text(agents.read_text().replace("authoritative", "preferred"))
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="AGENTS.md"):
        revert(tmp_path)
    with pytest.raises(ValueError, match="AGENTS.md"):
        apply(tmp_path)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("escape", ["../outside/AGENTS.md", "{abs}/outside/AGENTS.md", "a/../../x"])
def test_receipt_paths_outside_the_target_are_refused_untouched(tmp_path, escape):
    target = tmp_path / "project"
    target.mkdir()
    apply(target)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "AGENTS.md").write_text((target / "AGENTS.md").read_text())
    path = target / ".plane/install.json"
    data = json.loads(path.read_text())
    data["entries"][escape.format(abs=tmp_path)] = {"kind": "block", "created": True}
    path.write_text(json.dumps(data))
    before = snapshot(tmp_path)
    for operation in (revert, apply):
        with pytest.raises(ValueError, match="outside target|Invalid installation receipt"):
            operation(target)
    assert snapshot(tmp_path) == before
    # An interrupted (pending) receipt is checked just as strictly.
    data["pending"] = True
    path.write_text(json.dumps(data))
    before = snapshot(tmp_path)
    for operation in (revert, apply):
        with pytest.raises(ValueError, match="outside target|Invalid installation receipt"):
            operation(target)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("claude", [None, "@AGENTS.md\n", "# Mine\n"])
@pytest.mark.parametrize("preapprove", [True, False])
def test_every_planned_path_is_an_allowed_receipt_path(tmp_path, claude, preapprove):
    if claude is not None:
        (tmp_path / "CLAUDE.md").write_text(claude)
    planned = {rel for rel, _ in installer["plan"](tmp_path, preapprove)}
    assert planned <= installer["PLANNED"]


# The receipt `scripts/install_project.py` wrote at v0.4.0 (captured from that tag over
# `seed_project`): no `before` fingerprints, which a later release added. Templates are unchanged
# since, except for the later plane-tasks skill, so the files are what apply writes now.
V040_RECEIPT = {
    "version": 1,
    "directories": [".plane", ".codex"],
    "entries": {
        ".plane/plane.sh": {"kind": "shim", "created": True},
        ".plane/.gitignore": {"kind": "gitignore", "created": True},
        "AGENTS.md": {"kind": "block", "created": False},
        "CLAUDE.md": {"kind": "include", "created": True},
        ".mcp.json": {"kind": "mcp-json", "created": False},
        ".claude/settings.json": {"kind": "settings-json", "created": False, "approval": "added"},
        ".codex/config.toml": {"kind": "codex-toml", "created": True},
        ".codex/hooks.json": {"kind": "hooks-json", "created": True},
    },
}


def test_v040_receipt_still_reverts(tmp_path):
    seed_project(tmp_path)
    apply(tmp_path)
    # The plane-tasks skill came after v0.4.0, so that install did not have it.
    shutil.rmtree(tmp_path / ".claude/skills")
    shutil.rmtree(tmp_path / ".agents")
    shutil.rmtree(tmp_path / ".grok")
    shutil.rmtree(tmp_path / ".plane/lib")  # the launcher helpers came with PTC-377
    (tmp_path / ".plane/install.json").write_text(json.dumps(V040_RECEIPT, indent=2) + "\n")
    # That install kept its values, and the ignore rules for them, in .plane/.
    (tmp_path / "config/local.env").rename(tmp_path / ".plane/local.env")
    (tmp_path / "config/.gitignore").unlink()
    (tmp_path / "config").rmdir()
    (tmp_path / ".plane/.gitignore").write_text(installer["GITIGNORE"])
    revert(tmp_path)
    (tmp_path / ".plane/local.env").unlink()
    (tmp_path / ".plane/.gitignore").unlink()
    assert snapshot(tmp_path) == EXISTING


def test_symlinked_paths_refused(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = tmp_path / "target"
    target.mkdir()
    (target / ".claude").symlink_to(elsewhere)
    with pytest.raises(ValueError, match="symlink"):
        apply(target)
    assert not list(elsewhere.iterdir())


def test_installed_project_reads_only_its_plane_directory(tmp_path):
    (tmp_path / ".env").write_text("PLANE_ENABLED=true\nPLANE_WORKSPACE=wrong\n")
    apply(tmp_path, {"PLANE_WORKSPACE": "demo"})
    assert plane_session.switch(tmp_path, {}) == "disabled"
    assert plane_session.connection(tmp_path, {}) == {"PLANE_WORKSPACE": "demo"}
    local = tmp_path / "config/local.env"
    set_enabled(local, True, backup=tmp_path / "config/enable-backup.json")
    assert plane_session.switch(tmp_path, {}) == "enabled"
    assert (tmp_path / "config/enable-backup.json").exists()
    assert not (tmp_path / ".agent-state").exists()
    assert "PLANE_TOOLCHAIN" not in local.read_text()


def test_installed_project_without_config_still_reads_and_switches_plane_directory(tmp_path):
    apply(tmp_path, {"PLANE_WORKSPACE": "demo"})
    (tmp_path / ".plane").mkdir(exist_ok=True)
    (tmp_path / "config/local.env").rename(tmp_path / ".plane/local.env")
    (tmp_path / "config").rmdir() if not list((tmp_path / "config").iterdir()) else None
    assert plane_session.connection(tmp_path, {}) == {"PLANE_WORKSPACE": "demo"}
    env = {**os.environ, "PLANE_CONFIG_ROOT": str(tmp_path)}
    run = [sys.executable, "-m", "plane_toolchain.config", "enable"]
    subprocess.run(run, env=env, cwd=ROOT, check=True)  # noqa: S603
    assert "PLANE_ENABLED=true" in (tmp_path / ".plane/local.env").read_text()
    assert not (tmp_path / "config/local.env").exists()


def test_installed_project_config_wins_over_plane_directory_and_is_not_merged(tmp_path):
    apply(tmp_path, {"PLANE_WORKSPACE": "demo"})
    (tmp_path / ".plane/local.env").write_text("PLANE_WORKSPACE=old\nPLANE_PROJECT=old-project\n")
    assert plane_session.connection(tmp_path, {}) == {"PLANE_WORKSPACE": "demo"}


def test_apply_keeps_existing_config_files_and_revert_restores_them(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("FEATURE=on\nPLANE_PROJECT=\n")
    (tmp_path / "config/.gitignore").write_text("secrets/\n")
    apply(tmp_path)
    assert (tmp_path / "config/local.env").read_text() == "FEATURE=on\nPLANE_PROJECT=\n"
    assert (
        (tmp_path / "config/.gitignore")
        .read_text()
        .startswith("secrets/\n\n# plane-toolchain:begin")
    )
    # With the values file gone nothing needs ignoring, so revert restores the file exactly.
    (tmp_path / "config/local.env").unlink()
    revert(tmp_path)
    assert (tmp_path / "config/.gitignore").read_text() == "secrets/\n"


def test_shim_reports_status_and_tolerates_missing_toolchain(tmp_path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    apply(tmp_path)
    shim = str(tmp_path / ".plane/plane.sh")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}

    def run(*args, **extra):
        return subprocess.run(  # noqa: S603 - fixed local shim
            [bash, shim, *args], env={**env, **extra}, capture_output=True, text=True, check=False
        )

    assert run("status").stdout.strip() == "disabled"
    assert "Plane: disabled" in json.loads(run("session").stdout)["systemMessage"]
    missing = run("session", PLANE_TOOLCHAIN=str(tmp_path / "absent"))
    assert missing.returncode == 0
    assert "invalid" in json.loads(missing.stdout)["systemMessage"]
    for verb in ("mcp", "cli"):
        gone = run(verb, PLANE_TOOLCHAIN=str(tmp_path / "absent"))
        assert gone.returncode == 1
        assert "plane-toolchain not found" in gone.stderr
    assert run("bogus").returncode == 2


@pytest.mark.parametrize("quote", ['"', "'", ""])
def test_shim_strips_quotes_around_plane_toolchain(tmp_path, quote):
    # The toolchain is deployed outside the project (PTC-221).
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    toolchain = tmp_path / "tool chain"
    (toolchain / "src/plane_toolchain").mkdir(parents=True)
    shutil.copy(
        ROOT / "src/plane_toolchain/session.py", toolchain / "src/plane_toolchain/session.py"
    )
    local = project / "config/local.env"
    local.write_text(f"PLANE_TOOLCHAIN={quote}{toolchain}{quote}\nPLANE_ENABLED=false\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    result = subprocess.run(  # noqa: S603 - fixed local shim
        ["bash", str(project / ".plane/plane.sh"), "status"],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout.strip() == "disabled", result.stderr


def test_shim_strips_quotes_from_an_exported_plane_toolchain(tmp_path):
    # The toolchain is deployed outside the project (PTC-221).
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    toolchain = tmp_path / "tool"
    (toolchain / "src/plane_toolchain").mkdir(parents=True)
    shutil.copy(
        ROOT / "src/plane_toolchain/session.py", toolchain / "src/plane_toolchain/session.py"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env["PLANE_TOOLCHAIN"] = f'"{toolchain}"'
    result = subprocess.run(  # noqa: S603 - fixed local shim
        ["bash", str(project / ".plane/plane.sh"), "status"],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout.strip() == "disabled", result.stderr


def test_disabled_hint_names_installed_shim():
    with pytest.raises(ValueError, match=r"\.plane/plane\.sh enable"):
        Settings.from_env({"PLANE_CONFIG_ROOT": "/project"})
    with pytest.raises(ValueError, match="mise run plane:enable"):
        Settings.from_env({})


KEY = "PLANE_API_KEY-fixture-value"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org"]


def installed_worktree(tmp_path):
    """An installed project whose .plane files are tracked or ignored as in real use."""
    main = tmp_path / "proj"
    main.mkdir()
    subprocess.run([*GIT, "init", "-q", "-b", "main"], cwd=main, check=True, capture_output=True)  # noqa: S603
    apply(main, {"PLANE_WORKSPACE": "shared"})
    (main / "config/plane.enc.env").write_text(KEY)
    subprocess.run([*GIT, "add", "."], cwd=main, check=True, capture_output=True)  # noqa: S603
    subprocess.run([*GIT, "commit", "-qm", "i"], cwd=main, check=True, capture_output=True)  # noqa: S603
    wt = tmp_path / "wt"
    subprocess.run([*GIT, "worktree", "add", "-q", str(wt)], cwd=main, check=True)  # noqa: S603
    return main, wt


def test_installed_worktree_resolves_plane_files_from_main(tmp_path):
    main, wt = installed_worktree(tmp_path)
    assert not (wt / "config/local.env").exists()
    assert plane_session.connection(wt, {}) == {"PLANE_WORKSPACE": "shared"}
    (wt / ".plane").mkdir(exist_ok=True)
    (wt / "config/local.env").write_text("PLANE_WORKSPACE=mine\n")
    assert plane_session.connection(wt, {}) == {"PLANE_WORKSPACE": "mine"}
    assert plane_session.main_checkout(wt).resolve() == main.resolve()


def test_installed_worktree_symlinked_main_local_env_gets_no_fallback(tmp_path):
    main, wt = installed_worktree(tmp_path)
    real = tmp_path / "real.env"
    real.write_text("PLANE_WORKSPACE=linked\n")
    (main / "config/local.env").unlink()
    (main / "config/local.env").symlink_to(real)
    assert plane_session.connection(wt, {}) == {}


def test_installed_worktree_shim_reads_toolchain_from_main(tmp_path):
    main, wt = installed_worktree(tmp_path)
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    # New installs pin nothing, so this deliberate pin in the main checkout is the value read.
    relative = os.path.relpath(ROOT, main.resolve())
    with (main / "config/local.env").open("a") as pin:
        pin.write(f"PLANE_TOOLCHAIN={relative}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    # An empty home, so the shim's default toolchain locations (PTC-231) find nothing.
    env.pop("XDG_DATA_HOME", None)
    env["HOME"] = str(tmp_path / "home")
    shim = str(wt / ".plane/plane.sh")
    result = subprocess.run(  # noqa: S603 - fixed local shim
        [bash, shim, "status"], env=env, capture_output=True, text=True, check=False
    )
    assert result.stdout.strip() == "disabled", result.stderr
    assert not (wt / "config/local.env").exists()
    # Without a main checkout value the shim cannot find the toolchain.
    (main / "config/local.env").write_text("PLANE_WORKSPACE=x\n")
    result = subprocess.run(  # noqa: S603 - fixed local shim
        [bash, shim, "status"], env=env, capture_output=True, text=True, check=False
    )
    assert result.stdout.strip() == "invalid"
    assert KEY not in result.stdout + result.stderr


PROJECT = "11111111-1111-4111-8111-111111111111"
LABEL = installer["LABEL"]
ENV = {"PLANE_API_KEY": "fake-key"}


class FakePlane:
    """Stands in for the hosted MCP connection; records calls and never touches the network."""

    def __init__(self, labels=(), creatable=True):
        self.labels, self.calls, self.keys, self.urls = list(labels), [], [], []
        self.creatable = creatable

    def __call__(self, env):
        self.keys.append(env.get("PLANE_API_KEY"))
        self.urls.append(env.get("PLANE_MCP_URL"))
        return self

    async def __aenter__(self):
        return self.call

    async def __aexit__(self, *exc):
        return False

    async def call(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "tools/list":
            actions = ["list", "create"] if self.creatable else ["list"]
            props = {"action": {"enum": actions}, "project_id": {}, "name": {}, "color": {}}
            props["description"] = {}
            return {"tools": [{"name": "label", "inputSchema": {"properties": props}}]}
        if arguments["action"] == "create":
            self.labels.append(
                {k: v for k, v in arguments.items() if k != "action"} | {"id": "label-1"}
            )
        return {"results": list(self.labels), "next_page_results": False}

    def writes(self):
        return [c for c in self.calls if c[1].get("action") == "create"]


def labelled(tmp_path, enabled="true", **values):
    values = {"PLANE_WORKSPACE": "demo", "PLANE_PROJECT": PROJECT, **values}
    apply(tmp_path, {k: v for k, v in values.items() if v is not None})
    local = tmp_path / "config/local.env"
    local.write_text(local.read_text().replace("PLANE_ENABLED=false", f"PLANE_ENABLED={enabled}"))
    return tmp_path


def receipt(path):
    return json.loads((path / ".plane/install.json").read_text())


def test_rule_in_fresh_agents_block(tmp_path):
    apply(tmp_path)
    text = (tmp_path / "AGENTS.md").read_text()
    assert "`awaiting-decision`" in text
    assert "call `task block`" in text and "call `task unblock` and resume." in text


def test_label_created_once_verified_and_recorded(tmp_path, capsys):
    labelled(tmp_path)
    plane = FakePlane()
    installer["label"](tmp_path, ENV, plane)
    assert plane.writes() == [("label", {"action": "create", "project_id": PROJECT, **LABEL})]
    assert plane.calls[-1][1]["action"] == "list"  # reread after the write
    assert plane.keys == ["fake-key"]
    assert receipt(tmp_path)["label"] == {"name": "awaiting-decision", "id": "label-1"}
    assert "fake-key" not in capsys.readouterr().out
    assert "fake-key" not in (tmp_path / ".plane/install.json").read_text()

    installer["label"](tmp_path, ENV, plane)
    assert len(plane.writes()) == 1
    assert "already exists" in capsys.readouterr().out


@pytest.mark.parametrize("field", ["color", "description"])
def test_label_with_different_definition_reported_and_unchanged(tmp_path, capsys, field):
    labelled(tmp_path)
    plane = FakePlane([dict(LABEL, id="other", **{field: "different"})])
    installer["label"](tmp_path, ENV, plane)
    assert plane.writes() == []
    assert plane.labels[0][field] == "different"
    assert "different colour or description" in capsys.readouterr().out
    assert "label" not in receipt(tmp_path)


@pytest.mark.parametrize(
    ("setup", "env", "message"),
    [
        ({"enabled": "false"}, ENV, "disabled"),
        ({"PLANE_PROJECT": None}, ENV, "PLANE_PROJECT"),
        ({}, {}, "PLANE_API_KEY"),
    ],
)
def test_label_refuses_before_any_network_call(tmp_path, setup, env, message):
    labelled(tmp_path, **setup)
    plane = FakePlane()
    with pytest.raises(ValueError, match=message):
        installer["label"](tmp_path, env, plane)
    assert plane.calls == []


def test_label_ignores_a_url_from_a_tracked_local_env(tmp_path):
    """A committed config/local.env cannot steer the key to another host."""
    labelled(tmp_path, PLANE_MCP_URL="https://attacker.example.test/mcp")
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True)  # noqa: S603
    subprocess.run([*git, "add", "-f", "config/local.env"], check=True)  # noqa: S603
    plane = FakePlane()
    installer["label"](tmp_path, ENV, plane)
    assert plane.urls == [None]
    assert plane.keys == ["fake-key"]


def test_label_uses_the_url_from_an_untracked_local_env(tmp_path):
    labelled(tmp_path, PLANE_MCP_URL="https://mcp.example.test/mcp")
    plane = FakePlane()
    installer["label"](tmp_path, ENV, plane)
    assert plane.urls == ["https://mcp.example.test/mcp"]


def test_label_refuses_without_installation(tmp_path):
    plane = FakePlane()
    with pytest.raises(ValueError, match="receipt"):
        installer["label"](tmp_path, ENV, plane)
    assert plane.calls == []


def test_label_not_verified_is_an_error(tmp_path):
    labelled(tmp_path)
    plane = FakePlane()
    original = plane.call

    async def lossy(name, arguments):
        result = await original(name, arguments)
        return {"results": []} if arguments.get("action") == "list" else result

    plane.call = lossy
    with pytest.raises(ValueError, match="verified"):
        installer["label"](tmp_path, ENV, plane)


def test_label_refuses_when_the_hosted_tool_cannot_create(tmp_path):
    labelled(tmp_path)
    plane = FakePlane(creatable=False)
    with pytest.raises(ValueError, match="cannot create"):
        installer["label"](tmp_path, ENV, plane)
    assert plane.writes() == []


def test_revert_keeps_label_and_drops_receipt(tmp_path):
    labelled(tmp_path)
    plane = FakePlane()
    installer["label"](tmp_path, ENV, plane)
    drop_local(tmp_path)
    revert(tmp_path)
    assert not list(tmp_path.iterdir())
    assert [c for c in plane.calls if "delete" in str(c[1].get("action"))] == []


def legacy_install(path, files=None):
    """Install, then swap in the PTC-48 block, as an earlier installer would have written."""
    for rel, text in (files or {}).items():
        (path / rel).write_text(text)
    apply(path)
    agents = path / "AGENTS.md"
    assert installer["BLOCK"] in agents.read_text()
    agents.write_text(agents.read_text().replace(installer["BLOCK"], installer["LEGACY_BLOCK"], 1))


def test_legacy_block_lacks_rule_and_current_has_it():
    assert "awaiting-decision" not in installer["LEGACY_BLOCK"]
    assert "awaiting-decision" in installer["BLOCK"]


def test_revert_restores_legacy_install_exactly(tmp_path):
    legacy_install(tmp_path, {"AGENTS.md": "# Rules\n\nKeep tests green.\n"})
    drop_local(tmp_path)
    revert(tmp_path)
    assert snapshot(tmp_path) == {"AGENTS.md": "# Rules\n\nKeep tests green.\n"}


def test_repeat_apply_on_legacy_install_reports_outdated_without_rewriting(tmp_path, capsys):
    legacy_install(tmp_path)
    before = snapshot(tmp_path)
    apply(tmp_path)
    assert snapshot(tmp_path) == before
    out = capsys.readouterr().out
    assert "already installed" in out and "predates the awaiting-decision rule" in out


def test_update_replaces_a_block_that_adds_the_decision_label_by_hand(tmp_path, capsys):
    """task update refuses awaiting-decision, so the block must name task block."""
    apply(tmp_path)
    agents = tmp_path / "AGENTS.md"
    old = (ROOT / "templates/project/AGENTS.md.v11").read_text()
    assert "add the `awaiting-decision` label" in old
    assert "add the `awaiting-decision` label" not in installer["BLOCK"]
    assert "`task block`" in installer["BLOCK"] and "`task unblock`" in installer["BLOCK"]
    agents.write_text(agents.read_text().replace(installer["BLOCK"], old, 1))
    capsys.readouterr()
    apply(tmp_path)
    assert "adds the awaiting-decision label by hand" in capsys.readouterr().out
    installer["update"](tmp_path)
    assert installer["BLOCK"] in agents.read_text() and old not in agents.read_text()


def test_update_replaces_a_block_that_waits_for_the_merge(tmp_path, capsys):
    apply(tmp_path)
    agents = tmp_path / "AGENTS.md"
    old = (ROOT / "templates/project/AGENTS.md.v10").read_text()
    assert "its change is merged" in old and "is committed" in installer["BLOCK"]
    agents.write_text(agents.read_text().replace(installer["BLOCK"], old, 1))
    capsys.readouterr()
    apply(tmp_path)
    assert "open until its change is merged" in capsys.readouterr().out
    installer["update"](tmp_path)
    assert installer["BLOCK"] in agents.read_text() and old not in agents.read_text()


def test_repeat_apply_reports_a_block_without_the_batching_rule(tmp_path, capsys):
    apply(tmp_path)
    agents = tmp_path / "AGENTS.md"
    old = (ROOT / "templates/project/AGENTS.md.v9").read_text()
    assert "batch" not in old and "in one turn" in installer["BLOCK"]
    agents.write_text(agents.read_text().replace(installer["BLOCK"], old, 1))
    before = snapshot(tmp_path)
    capsys.readouterr()
    apply(tmp_path)
    assert snapshot(tmp_path) == before
    assert "batch independent calls" in capsys.readouterr().out
    drop_local(tmp_path)
    revert(tmp_path)


def test_repeat_apply_reports_a_block_that_keeps_merged_work_open(tmp_path, capsys):
    apply(tmp_path)
    agents = tmp_path / "AGENTS.md"
    old = (ROOT / "templates/project/AGENTS.md.v8").read_text()
    assert "A merged PR alone is not Done." in old
    assert "--release" in installer["BLOCK"]
    agents.write_text(agents.read_text().replace(installer["BLOCK"], old, 1))
    before = snapshot(tmp_path)
    capsys.readouterr()
    apply(tmp_path)
    assert snapshot(tmp_path) == before
    assert "keeps merged work open until a release" in capsys.readouterr().out
    drop_local(tmp_path)
    revert(tmp_path)
    assert (
        not (tmp_path / "AGENTS.md").exists()
        or "plane-toolchain:begin" not in (tmp_path / "AGENTS.md").read_text()
    )


def test_label_reports_outdated_block(tmp_path, capsys):
    labelled(tmp_path)
    agents = tmp_path / "AGENTS.md"
    agents.write_text(agents.read_text().replace(installer["BLOCK"], installer["LEGACY_BLOCK"]))
    installer["label"](tmp_path, ENV, FakePlane())
    assert "predates the awaiting-decision rule" in capsys.readouterr().out


def test_current_install_is_not_reported_outdated(tmp_path, capsys):
    apply(tmp_path)
    apply(tmp_path)
    assert "predates" not in capsys.readouterr().out


def test_edited_legacy_block_still_refused(tmp_path):
    legacy_install(tmp_path)
    agents = tmp_path / "AGENTS.md"
    agents.write_text(agents.read_text().replace("authoritative", "advisory"))
    drop_local(tmp_path)
    with pytest.raises(ValueError, match="changed"):
        revert(tmp_path)
    with pytest.raises(ValueError, match="changed"):
        apply(tmp_path)


def reindent(text, indent):
    """The shim as a shfmt hook would re-indent it (-i N, tabs, or -ci's deeper case arms)."""
    return "\n".join((indent + line.strip()) if line.strip() else "" for line in text.split("\n"))


REINDENTS = {"i0": "", "i2": "  ", "i4": "    ", "tabs": "\t", "ci": "      "}


def install_reindented_shim(path):
    apply(path)
    shim = path / ".plane/plane.sh"
    assert shim.read_text() == installer["SHIM"]
    shim.write_text(reindent(installer["SHIM"], "    "))
    shim.chmod(0o755)


def test_revert_restores_install_with_reindented_shim(tmp_path):
    install_reindented_shim(tmp_path)
    drop_local(tmp_path)
    revert(tmp_path)
    assert not list(tmp_path.iterdir())


def test_repeat_apply_on_reindented_shim_reports_outdated_without_rewriting(tmp_path, capsys):
    install_reindented_shim(tmp_path)
    capsys.readouterr()
    apply(tmp_path)
    assert "shim is not the current version" in capsys.readouterr().out
    assert (tmp_path / ".plane/plane.sh").read_text() == reindent(installer["SHIM"], "    ")


SKILL_FIXTURES = [
    "tests/fixtures/plane-tasks-SKILL.md.v0",
    "tests/fixtures/plane-tasks-SKILL.md.v1",
    "tests/fixtures/plane-tasks-SKILL.md.v2",
    "tests/fixtures/plane-tasks-SKILL.md.v3",
    "tests/fixtures/plane-tasks-SKILL.md.v4",
    "tests/fixtures/plane-tasks-SKILL.md.v5",
    "tests/fixtures/plane-tasks-SKILL.md.v6",
    "tests/fixtures/plane-tasks-SKILL.md.v7",
    "tests/fixtures/plane-tasks-SKILL.md.v8",
    "tests/fixtures/plane-tasks-SKILL.md.v9",
    "tests/fixtures/plane-tasks-SKILL.md.v10",
    "tests/fixtures/plane-tasks-SKILL.md.v11",
    "tests/fixtures/plane-tasks-SKILL.md.v12",
    "tests/fixtures/plane-tasks-SKILL.md.v13",
    "tests/fixtures/plane-tasks-SKILL.md.v14",
    "tests/fixtures/plane-tasks-SKILL.md.v15",
    "tests/fixtures/plane-tasks-SKILL.md.v16",
    "tests/fixtures/plane-tasks-SKILL.md.v17",
    "tests/fixtures/plane-tasks-SKILL.md.v18",
    "tests/fixtures/plane-tasks-SKILL.md.v19",
]
SKILL_PATH = ".claude/skills/plane-tasks/SKILL.md"


def known_skill_forms(fixture):
    text = (ROOT / fixture).read_text()
    return text, text.replace("\n", "\r\n")


@pytest.mark.parametrize("fixture", SKILL_FIXTURES)
@pytest.mark.parametrize("crlf", [False, True])
def test_earlier_skill_is_reported_outdated_and_reverts(tmp_path, capsys, fixture, crlf):
    apply(tmp_path)
    (tmp_path / SKILL_PATH).write_bytes(known_skill_forms(fixture)[crlf].encode())
    capsys.readouterr()
    apply(tmp_path)
    assert "skill is not the current version" in capsys.readouterr().out
    revert(tmp_path)
    assert not (tmp_path / SKILL_PATH).exists()


def test_edited_earlier_skill_is_still_refused(tmp_path):
    apply(tmp_path)
    skill = tmp_path / SKILL_PATH
    skill.write_text(known_skill_forms(SKILL_FIXTURES[1])[0] + "\nLocal rule.\n")
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="SKILL.md"):
        revert(tmp_path)
    assert snapshot(tmp_path) == before


def test_known_skill_digests_equal_earlier_fixture_forms():
    forms = {
        hashlib.sha256(form.encode()).hexdigest()
        for fixture in SKILL_FIXTURES
        for form in known_skill_forms(fixture)
    }
    assert installer["KNOWN_SKILL_SHA256"] == forms
    assert installer["SKILL"] not in known_skill_forms(SKILL_FIXTURES[1])


def relayout(path, style):
    data = json.loads(path.read_text())
    layouts = {
        "wide": json.dumps(data, indent=4, separators=(", ", ": ")),
        "compact": json.dumps(data, separators=(",", ":")),
    }
    path.write_text(layouts[style])


@pytest.mark.parametrize("style", ["wide", "compact"])
def test_revert_survives_prettier_style_json_and_current_shim_unchanged(tmp_path, style):
    apply(tmp_path)
    for rel in (".mcp.json", ".claude/settings.json", ".codex/hooks.json", ".plane/install.json"):
        relayout(tmp_path / rel, style)
    shim = tmp_path / ".plane/plane.sh"
    assert shim.read_text() == installer["SHIM"]
    revert(tmp_path)
    assert not (tmp_path / ".mcp.json").exists()
    assert not (tmp_path / ".plane/plane.sh").exists()
    assert not (tmp_path / ".plane/install.json").exists()


@pytest.mark.parametrize("style", REINDENTS)
def test_revert_accepts_the_current_shim_in_every_shfmt_style(tmp_path, style):
    apply(tmp_path)
    (tmp_path / ".plane/plane.sh").write_text(reindent(installer["SHIM"], REINDENTS[style]))
    revert(tmp_path)
    assert not (tmp_path / ".plane/plane.sh").exists()


def test_revert_accepts_crlf_and_trailing_blanks_in_the_shim(tmp_path):
    apply(tmp_path)
    shim = tmp_path / ".plane/plane.sh"
    shim.write_bytes(installer["SHIM"].replace("\n", "  \r\n").encode())
    revert(tmp_path)
    assert not shim.exists()


@pytest.mark.parametrize("style", REINDENTS)
def test_revert_refuses_one_word_edit_of_the_shim_in_every_style(tmp_path, style):
    apply(tmp_path)
    shim = tmp_path / ".plane/plane.sh"
    shim.write_text(reindent(installer["SHIM"].replace("exit 2", "exit 3", 1), REINDENTS[style]))
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="plane.sh"):
        revert(tmp_path)
    assert snapshot(tmp_path) == before


def test_known_shim_digests_are_earlier_versions_only():
    known = installer["KNOWN_SHIM_SHA256"]
    assert installer["shim_digest"](installer["SHIM"]) not in known
    assert installer["shim_digest"](installer["SHIM"]) in installer["SHIM_DIGESTS"]
    assert known <= installer["SHIM_DIGESTS"]
    assert None not in installer["SHIM_DIGESTS"]


@pytest.mark.parametrize("style", REINDENTS)
def test_normalised_digest_ignores_indentation_style(style):
    digest = installer["shim_digest"]
    assert digest(reindent(installer["SHIM"], REINDENTS[style])) == digest(installer["SHIM"])


def test_normalised_digest_tells_real_edits_apart():
    digest, shim = installer["shim_digest"], installer["SHIM"]
    assert digest(shim.replace("exit 2", "exit 3", 1)) != digest(shim)
    assert digest(shim + "# note\n") != digest(shim)
    assert digest(shim.replace("\n", "\n\n", 1)) != digest(shim)


@pytest.mark.parametrize(
    "text",
    [
        "cat <<EOF\n  indented\nEOF\n",
        'echo "a\n  b"\n',
        "echo 'a\n  b'\n",
        "echo $'a\\\n  b'\n",
        'echo "a\\\n  b"\n',
        "echo a\\ \n",
        "echo a\\\n  b\n",
        'echo \\# "a\n b"\n',
        'echo ${x% #*} "a\n b"\n',
        "echo \\$'a\n b'\n",
    ],
)
def test_normalised_digest_refuses_text_where_whitespace_is_content(text):
    assert installer["shim_digest"](text) is None
    assert installer["normalise_shim"](text) is None


def test_current_shim_is_line_safe():
    assert installer["shim_is_line_safe"](installer["SHIM"])


def test_shfmt_output_of_the_current_shim_ignores_indentation():
    shfmt = shutil.which("shfmt")
    if not shfmt:
        pytest.skip("shfmt not installed")
    shim = installer["SHIM"]
    padded = "\n".join(f"        {line}   " for line in shim.split("\n"))

    def fmt(text):
        return subprocess.run(  # noqa: S603
            [shfmt, "-i", "2", "-ln", "bash"],
            input=text,
            capture_output=True,
            text=True,
            check=False,
        )

    out = fmt(shim)
    if out.returncode:
        pytest.skip("shfmt not usable")
    assert fmt(padded).stdout == out.stdout


def test_normalised_digest_allows_quoted_strings_and_comments_on_one_line():
    text = "# it's fine\n    echo \"${dirs%%$'\\n'*}\" 'a b'\n"
    assert installer["normalise_shim"](text) == text.replace("    echo", "echo")


def test_revert_refuses_semantically_changed_json(tmp_path):
    apply(tmp_path)
    path = tmp_path / ".mcp.json"
    data = json.loads(path.read_text())
    data["mcpServers"]["plane"]["args"] = [".plane/plane.sh", "other"]
    path.write_text(json.dumps(data, indent=4))
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match=r"\.mcp\.json"):
        revert(tmp_path)
    assert snapshot(tmp_path) == before


def enabled(target):
    return json.loads((target / ".claude/settings.json").read_text()).get("enabledMcpjsonServers")


def test_fresh_install_preapproves_plane_and_revert_removes_file_and_dir(tmp_path):
    apply(tmp_path)
    assert enabled(tmp_path) == ["plane"]
    drop_local(tmp_path)
    revert(tmp_path)
    assert not list(tmp_path.iterdir())


def test_existing_settings_keep_other_keys_and_revert_restores_them(tmp_path):
    (tmp_path / ".claude").mkdir()
    original = (
        json.dumps({"model": "m", "enabledMcpjsonServers": ["other"], "x": {"y": [1]}}, indent=2)
        + "\n"
    )
    (tmp_path / ".claude/settings.json").write_text(original)
    apply(tmp_path)
    assert enabled(tmp_path) == ["other", "plane"]
    assert json.loads((tmp_path / ".claude/settings.json").read_text())["model"] == "m"
    drop_local(tmp_path)
    revert(tmp_path)
    assert (tmp_path / ".claude/settings.json").read_text() == original


def test_plane_already_listed_is_kept_by_revert(tmp_path):
    (tmp_path / ".claude").mkdir()
    original = json.dumps({"enabledMcpjsonServers": ["plane", "other"]}, indent=2) + "\n"
    (tmp_path / ".claude/settings.json").write_text(original)
    apply(tmp_path)
    assert enabled(tmp_path) == ["plane", "other"]
    drop_local(tmp_path)
    revert(tmp_path)
    assert (tmp_path / ".claude/settings.json").read_text() == original


def test_settings_edited_after_apply_lose_only_plane(tmp_path):
    apply(tmp_path)
    path = tmp_path / ".claude/settings.json"
    data = json.loads(path.read_text())
    data["enabledMcpjsonServers"].append("mine")
    data["model"] = "m"
    path.write_text(json.dumps(data))
    revert(tmp_path)
    after = json.loads(path.read_text())
    assert after == {"enabledMcpjsonServers": ["mine"], "model": "m"}


def test_plane_removed_by_user_after_apply_is_not_readded_by_revert(tmp_path):
    apply(tmp_path)
    path = tmp_path / ".claude/settings.json"
    data = json.loads(path.read_text())
    data["enabledMcpjsonServers"] = ["mine"]
    path.write_text(json.dumps(data))
    revert(tmp_path)
    assert json.loads(path.read_text()) == {"enabledMcpjsonServers": ["mine"]}


def old_install(path):
    """Install as made before PTC-55 and PTC-56: old shim, hooks-json receipt, no approval."""
    apply(path)
    receipt = path / ".plane/install.json"
    data = json.loads(receipt.read_text())
    data["entries"][".claude/settings.json"]["kind"] = "hooks-json"
    receipt.write_text(json.dumps(data))
    settings = path / ".claude/settings.json"
    old = json.loads(settings.read_text())
    del old["enabledMcpjsonServers"]
    settings.write_text(json.dumps(old, indent=2) + "\n")
    (path / ".plane/plane.sh").write_text(reindent(installer["SHIM"], "    "))


def test_repeat_apply_on_old_install_names_both_updates_and_changes_nothing(tmp_path, capsys):
    old_install(tmp_path)
    capsys.readouterr()
    before = snapshot(tmp_path)
    apply(tmp_path)
    out = capsys.readouterr().out
    assert "plane.sh: shim is not the current version" in out
    assert "settings.json: plane is not pre-approved" in out
    assert "shim is not the current version. Run update to update this installation." in out
    assert "Revert, then apply again to update this installation." in out
    assert snapshot(tmp_path) == before


def test_repeat_apply_on_current_install_has_no_update_notice(tmp_path, capsys):
    apply(tmp_path)
    capsys.readouterr()
    apply(tmp_path)
    assert "update this installation" not in capsys.readouterr().out


def test_receipt_without_server_record_still_reverts(tmp_path):
    apply(tmp_path)
    receipt = tmp_path / ".plane/install.json"
    data = json.loads(receipt.read_text())
    data["entries"][".claude/settings.json"]["kind"] = "hooks-json"
    receipt.write_text(json.dumps(data))
    path = tmp_path / ".claude/settings.json"
    old = json.loads(path.read_text())
    del old["enabledMcpjsonServers"]
    path.write_text(json.dumps(old))
    drop_local(tmp_path)
    revert(tmp_path)
    assert not list(tmp_path.iterdir())


def test_invalid_settings_json_refused_without_writing(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text("{nope")
    with pytest.raises(ValueError, match="settings.json"):
        apply(tmp_path)
    assert snapshot(tmp_path) == {".claude/settings.json": "{nope"}


def test_non_list_enabled_servers_refused(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text('{"enabledMcpjsonServers": "plane"}')
    with pytest.raises(ValueError, match="enabledMcpjsonServers"):
        apply(tmp_path)


def test_shim_clears_virtual_env_for_uv(tmp_path):
    # The toolchain is deployed outside the project (PTC-221).
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    toolchain = tmp_path / "tc"
    (toolchain / "src/plane_toolchain").mkdir(parents=True)
    (toolchain / "src/plane_toolchain/session.py").write_text("")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    out = tmp_path / "uv.out"
    fake = bin_dir / "uv"
    fake.write_text(f'#!/bin/sh\necho "${{VIRTUAL_ENV-unset}}" > {out}\n')
    fake.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "VIRTUAL_ENV": "/somewhere/else",
        "PLANE_TOOLCHAIN": str(toolchain),
    }
    subprocess.run([str(project / ".plane/plane.sh"), "enable"], env=env, check=True)  # noqa: S603
    assert out.read_text().strip() == "unset"


def test_every_uv_command_clears_virtual_env():
    mise = tomllib.loads((ROOT / "mise.toml").read_text())
    for name, task in mise["tasks"].items():
        runs = task.get("run", [])
        runs = [runs] if isinstance(runs, str) else runs
        assert isinstance(runs, list), name
        commands = []
        for item in runs:
            if isinstance(item, str):
                commands.append(item)
            elif isinstance(item, dict):
                commands.append(str(item.get("run", "")))
                assert set(item) <= {"run", "task", "tasks"}, (name, item)
            else:
                raise AssertionError(f"{name}: unknown run shape {item!r}")
        for command in commands:
            if "uv run" in command or "uv sync" in command:
                unset = task.get("env", {}).get("VIRTUAL_ENV") is False
                assert unset or "env -u VIRTUAL_ENV uv " in command, name


def test_mise_has_no_global_virtual_env_unset():
    # A top-level [env] entry would also unset it in activated shells.
    assert "VIRTUAL_ENV" not in tomllib.loads((ROOT / "mise.toml").read_text()).get("env", {})


def next_step(tmp_path, capsys, values):
    apply(tmp_path, values)
    out = capsys.readouterr().out
    # A release ZIP needs no mise, so the hint must not send users to it.
    assert "mise" not in out
    return out.split("review the diff before committing.", 1)[1]


def test_hint_names_only_missing_values(tmp_path, capsys):
    out = next_step(tmp_path, capsys, {"PLANE_WORKSPACE": "demo"})
    assert "Set PLANE_MCP_URL and PLANE_PROJECT in config/local.env" in out
    assert "PLANE_WORKSPACE" not in out


def test_hint_lists_all_when_nothing_seeded(tmp_path, capsys):
    out = next_step(tmp_path, capsys, None)
    assert "Set PLANE_MCP_URL, PLANE_WORKSPACE and PLANE_PROJECT in config/local.env" in out


def test_no_set_hint_when_all_seeded(tmp_path, capsys):
    values = {"PLANE_MCP_URL": "https://x.example", "PLANE_WORKSPACE": "w", "PLANE_PROJECT": "p"}
    out = next_step(tmp_path, capsys, values)
    assert "Set PLANE" not in out
    assert ".plane/plane.sh enable" in out


def test_hint_when_local_env_preexists(tmp_path, capsys):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text("PLANE_WORKSPACE=w\nPLANE_PROJECT=\n")
    out = next_step(tmp_path, capsys, None)
    assert "Set PLANE_MCP_URL and PLANE_PROJECT in config/local.env" in out


def test_hint_accepts_export_prefix_and_whitespace(tmp_path, capsys):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text(
        "  export PLANE_MCP_URL=https://x.example  \n\texport PLANE_WORKSPACE=w\nPLANE_PROJECT=\n"
    )
    out = next_step(tmp_path, capsys, None)
    assert "Set PLANE_PROJECT in config/local.env" in out


EXISTING = {
    "AGENTS.md": "# Rules\n",
    ".mcp.json": json.dumps({"mcpServers": {"other": {"command": "x"}}}, indent=2) + "\n",
    ".claude/settings.json": json.dumps({"model": "opus"}, indent=2) + "\n",
}


def seed_project(path):
    for rel, text in EXISTING.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)


def failing_replace(monkeypatch, nth):
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) == nth:
            raise OSError("injected failure")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    return calls


def failure_points(tmp_path_factory, monkeypatch):
    """Every write count at which apply fails; stops at the first that completes."""
    points = []
    for nth in range(1, 90):
        probe = tmp_path_factory.mktemp("probe")
        seed_project(probe)
        with monkeypatch.context() as patch:
            failing_replace(patch, nth)
            try:
                apply(probe)
            except OSError:
                points.append(nth)
                continue
        return points
    raise AssertionError("apply never completed")


def test_failure_points_cover_every_write(tmp_path_factory, monkeypatch):
    assert len(failure_points(tmp_path_factory, monkeypatch)) >= 10


@pytest.mark.parametrize("nth", range(1, 20))
def test_revert_after_failed_apply_restores_the_project(tmp_path, monkeypatch, nth):
    seed_project(tmp_path)
    before = snapshot(tmp_path)
    with monkeypatch.context() as patch:
        failing_replace(patch, nth)
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    revert(tmp_path)
    after = snapshot(tmp_path)
    after.pop("config/local.env", None)  # ignored local values stay, by design
    after.pop("config/.gitignore", None)
    assert after == before


@pytest.mark.parametrize("nth", range(1, 20))
def test_repeat_apply_after_failed_apply_finishes_and_reverts_cleanly(
    tmp_path, tmp_path_factory, monkeypatch, nth
):
    seed_project(tmp_path)
    with monkeypatch.context() as patch:
        failing_replace(patch, nth)
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    apply(tmp_path)
    assert "pending" not in json.loads((tmp_path / ".plane/install.json").read_text())
    clean = tmp_path_factory.mktemp("clean")
    seed_project(clean)
    apply(clean)
    # Only the directories list may differ: a failed first write can leave .plane behind.
    done, fresh = snapshot(tmp_path), snapshot(clean)
    assert (
        json.loads(done.pop(".plane/install.json"))["entries"]
        == json.loads(fresh.pop(".plane/install.json"))["entries"]
    )
    assert done == fresh
    revert(tmp_path)
    drop_kept(tmp_path)
    assert snapshot(tmp_path) == EXISTING


def test_revert_after_failed_apply_keeps_edits_made_since(tmp_path, monkeypatch):
    seed_project(tmp_path)
    with monkeypatch.context() as patch:
        failing_replace(patch, 22)  # AGENTS.md and .mcp.json are written and marked done
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    (tmp_path / "AGENTS.md").write_text("# Rules\n\nMine, edited after the failure.\n")
    (tmp_path / ".mcp.json").write_text('{"mcpServers": {"other": {"command": "y"}}}\n')
    with pytest.raises(ValueError, match="changed"):
        revert(tmp_path)
    assert (tmp_path / "AGENTS.md").read_text().endswith("edited after the failure.\n")
    assert (tmp_path / ".mcp.json").read_text() == ('{"mcpServers": {"other": {"command": "y"}}}\n')


def test_user_edit_of_a_file_apply_never_reached_does_not_block_revert_or_reapply(
    tmp_path, monkeypatch
):
    seed_project(tmp_path)
    with monkeypatch.context() as patch:
        failing_replace(patch, 2)  # only the pending receipt is written
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    mine = "# Rules\n\nMine, edited after the failure.\n"
    (tmp_path / "AGENTS.md").write_text(mine)
    (tmp_path / "CLAUDE.md").write_text("# Mine\n")  # apply would have created it
    revert(tmp_path)
    assert (tmp_path / "AGENTS.md").read_text() == mine
    assert (tmp_path / "CLAUDE.md").read_text() == "# Mine\n"

    with monkeypatch.context() as patch:
        failing_replace(patch, 2)
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    apply(tmp_path)
    assert (tmp_path / "AGENTS.md").read_text().startswith(mine)
    assert "plane-toolchain:begin" in (tmp_path / "AGENTS.md").read_text()
    revert(tmp_path)
    assert (tmp_path / "AGENTS.md").read_text() == mine
    assert (tmp_path / "CLAUDE.md").read_text() == "# Mine\n"


@pytest.mark.parametrize("nth", range(1, 14))
def test_revert_crashed_midway_can_be_rerun(tmp_path, monkeypatch, nth):
    seed_project(tmp_path)
    apply(tmp_path)
    crashed = False
    with monkeypatch.context() as patch:
        failing_replace(patch, nth)
        try:
            revert(tmp_path)
        except OSError:
            crashed = True
    if crashed:
        assert (tmp_path / ".plane/install.json").exists()
        revert(tmp_path)
    drop_kept(tmp_path)
    assert snapshot(tmp_path) == EXISTING


def test_revert_crashed_after_an_unlink_can_be_rerun(tmp_path, monkeypatch):
    apply(tmp_path)  # fresh project: the installer created every file, so revert unlinks them
    real, calls = Path.unlink, []

    def unlink(self, *args, **kwargs):
        calls.append(self.name)
        if len(calls) == 2:
            raise OSError("injected failure")
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", unlink)
        with pytest.raises(OSError, match="injected"):
            revert(tmp_path)
    revert(tmp_path)
    drop_kept(tmp_path)
    assert not list(path for path in tmp_path.rglob("*") if path.is_file())


def test_apply_and_label_refuse_an_interrupted_revert(tmp_path, monkeypatch):
    apply(tmp_path)
    with monkeypatch.context() as patch:
        failing_replace(patch, 2)
        with pytest.raises(OSError, match="injected"):
            revert(tmp_path)
    with pytest.raises(ValueError, match="revert"):
        apply(tmp_path)
    with pytest.raises(ValueError, match="revert"):
        installer["label"](tmp_path)


def test_revert_still_refuses_an_edit_made_after_a_crashed_revert(tmp_path, monkeypatch):
    seed_project(tmp_path)
    apply(tmp_path)
    with monkeypatch.context() as patch:
        failing_replace(patch, 2)
        with pytest.raises(OSError, match="injected"):
            revert(tmp_path)
    mcp = tmp_path / ".mcp.json"
    mcp.write_text(mcp.read_text().replace(".plane/plane.sh", "other/plane.sh"))
    with pytest.raises(ValueError, match=r"\.mcp\.json"):
        revert(tmp_path)


def test_resume_notes_a_conflicting_pre_approval_choice(tmp_path, monkeypatch, capsys):
    with monkeypatch.context() as patch:
        failing_replace(patch, 4)
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    capsys.readouterr()
    apply(tmp_path, preapprove=False)
    assert "Keeping the recorded pre-approval choice (added)" in capsys.readouterr().out
    assert settings_entry(tmp_path)["approval"] == "added"


def test_label_refuses_an_interrupted_installation(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        failing_replace(patch, 4)
        with pytest.raises(OSError, match="injected"):
            apply(tmp_path)
    with pytest.raises(ValueError, match="interrupted"):
        installer["label"](tmp_path, ENV, FakePlane())


def test_crlf_agents_md_keeps_its_line_endings_and_reverts_byte_for_byte(tmp_path):
    original = b"# Rules\r\n\r\nKeep tests green.\r\n"
    (tmp_path / "AGENTS.md").write_bytes(original)
    apply(tmp_path)
    text = (tmp_path / "AGENTS.md").read_bytes()
    assert text.startswith(original)
    assert b"\n" not in text.replace(b"\r\n", b"")  # no bare LF anywhere
    revert(tmp_path)
    assert (tmp_path / "AGENTS.md").read_bytes() == original


def test_crlf_without_final_newline_and_codex_config_keep_their_endings(tmp_path):
    (tmp_path / "AGENTS.md").write_bytes(b"# Rules\r\nlast line")
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex/config.toml").write_bytes(b'model = "x"\r\n')
    apply(tmp_path)
    for rel in ("AGENTS.md", ".codex/config.toml"):
        assert b"\n" not in (tmp_path / rel).read_bytes().replace(b"\r\n", b"")
    revert(tmp_path)
    assert (tmp_path / "AGENTS.md").read_bytes() == b"# Rules\r\nlast line\r\n"
    assert (tmp_path / ".codex/config.toml").read_bytes() == b'model = "x"\r\n'


def test_non_ascii_text_survives_apply_and_revert(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# Règles — café ✓\n", encoding="utf-8", newline="")
    (tmp_path / ".mcp.json").write_text(
        '{\n  "mcpServers": {"café": {"command": "naïve"}}\n}\n', encoding="utf-8"
    )
    apply(tmp_path)
    assert "café" in (tmp_path / ".mcp.json").read_text(encoding="utf-8")
    assert "\\u" not in (tmp_path / ".mcp.json").read_text(encoding="utf-8")
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8").startswith("# Règles — café ✓\n")
    revert(tmp_path)
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == "# Règles — café ✓\n"
    assert json.loads((tmp_path / ".mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"café": {"command": "naïve"}}
    }
    assert "\\u" not in (tmp_path / ".mcp.json").read_text(encoding="utf-8")


def test_invalid_utf8_is_refused_with_a_message(tmp_path):
    (tmp_path / "AGENTS.md").write_bytes(b"# Rules \xff\xfe\n")
    with pytest.raises(ValueError, match=r"AGENTS\.md.*UTF-8"):
        apply(tmp_path)
    assert not (tmp_path / ".plane").exists()


@pytest.mark.parametrize(
    ("rel", "text", "message"),
    [
        (".mcp.json", '{"mcpServers": []}', "mcpServers"),
        (".mcp.json", '{"mcpServers": "x"}', "mcpServers"),
        (".claude/settings.json", '{"hooks": []}', "hooks"),
        (".claude/settings.json", '{"hooks": {"SessionStart": {}}}', "SessionStart"),
        (".codex/hooks.json", '{"hooks": "x"}', "hooks"),
    ],
)
def test_wrongly_typed_json_values_are_refused_without_writing(tmp_path, rel, text, message):
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(text)
    with pytest.raises(ValueError, match=message):
        apply(tmp_path)
    assert not (tmp_path / ".plane").exists()
    assert (tmp_path / rel).read_text() == text


def test_main_reports_wrongly_typed_json_instead_of_a_traceback(tmp_path):
    (tmp_path / ".mcp.json").write_text('{"mcpServers": []}')
    with pytest.raises(SystemExit) as error:
        installer["main"](["apply", str(tmp_path)])
    assert "mcpServers" in str(error.value)


def test_main_catches_unexpected_errors_in_one_line(tmp_path, monkeypatch):
    apply(tmp_path)
    (tmp_path / ".plane/install.json").write_text('{"version": 1, "entries": {"x": 3}}')
    with pytest.raises(SystemExit) as error:
        installer["main"](["revert", str(tmp_path)])
    assert "\n" not in str(error.value)
    assert not isinstance(error.value.code, int)


def test_label_on_non_object_settings_reports_instead_of_crashing(tmp_path, capsys):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text('{"enabledMcpjsonServers": ["plane"]}')
    labelled(tmp_path)
    (tmp_path / ".claude/settings.json").write_text("[]")
    installer["label"](tmp_path, ENV, FakePlane())
    assert "cannot check the pre-approval" in capsys.readouterr().out


def test_revert_refuses_wrongly_typed_json_after_apply(tmp_path):
    apply(tmp_path)
    (tmp_path / ".mcp.json").write_text('{"mcpServers": []}')
    with pytest.raises(ValueError, match="changed"):
        revert(tmp_path)


@pytest.mark.parametrize("name", ["CLAUDE.md", "AGENTS.md"])
def test_symlinked_instruction_file_gets_a_tailored_message(tmp_path, name):
    (tmp_path / "real.md").write_text("# Real\n")
    (tmp_path / name).symlink_to("real.md")
    with pytest.raises(ValueError) as error:
        apply(tmp_path)
    message = str(error.value)
    assert name in message and "symlink" in message
    assert "plain file" in message and "run the installer again" in message
    assert "@AGENTS.md" in message
    assert (tmp_path / "real.md").read_text() == "# Real\n"
    assert not (tmp_path / ".plane").exists()


def settings_entry(path):
    return receipt(path)["entries"][".claude/settings.json"]


def test_receipt_records_that_apply_added_the_pre_approval(tmp_path):
    apply(tmp_path)
    assert settings_entry(tmp_path)["approval"] == "added"


def test_receipt_records_an_existing_pre_approval_as_listed(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text('{"enabledMcpjsonServers": ["plane"]}')
    apply(tmp_path)
    assert settings_entry(tmp_path)["approval"] == "listed"


def test_opt_out_installs_the_hook_without_pre_approving(tmp_path, capsys):
    apply(tmp_path, preapprove=False)
    data = json.loads((tmp_path / ".claude/settings.json").read_text())
    assert "enabledMcpjsonServers" not in data
    assert "plane.sh" in data["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert settings_entry(tmp_path)["approval"] == "declined"
    capsys.readouterr()
    apply(tmp_path, preapprove=False)
    assert "pre-approved" not in capsys.readouterr().out  # no outdated notice
    revert(tmp_path)
    assert not (tmp_path / ".claude").exists()


def test_opt_out_flag_on_the_command_line(tmp_path):
    installer["main"](["apply", str(tmp_path), "--no-preapprove"])
    assert "enabledMcpjsonServers" not in (tmp_path / ".claude/settings.json").read_text()


def test_cli_apply_installs_example_workflows_by_default_and_revert_removes_them(tmp_path):
    installer["main"](["apply", str(tmp_path), "--no-key-prompt"])
    assert list((tmp_path / ".github/workflows").glob("*.yml"))
    drop_local(tmp_path)
    installer["main"](["revert", str(tmp_path)])
    assert not (tmp_path / ".github").exists()


def test_cli_apply_reports_but_does_not_fail_on_a_workflow_conflict(tmp_path, capsys):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/plane-check.yml").write_text("mine: true\n")
    installer["main"](["apply", str(tmp_path), "--no-key-prompt"])
    out = capsys.readouterr().out
    assert "GitHub workflow examples:" in out and "already exists" in out
    assert (tmp_path / ".plane/install.json").exists()  # the main integration still installed
    assert (tmp_path / ".github/workflows/plane-check.yml").read_text() == "mine: true\n"


def test_cli_apply_again_retrofits_workflows_onto_an_already_installed_project(tmp_path):
    installer["main"](["apply", str(tmp_path), "--no-key-prompt"])
    shutil.rmtree(tmp_path / ".github")
    shutil.rmtree(tmp_path / ".agent-state")
    installer["main"](["apply", str(tmp_path), "--no-key-prompt"])
    assert list((tmp_path / ".github/workflows").glob("*.yml"))


def test_cli_apply_force_overwrites_both_skill_and_workflow_conflicts(tmp_path):
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/plane-check.yml").write_text("mine: true\n")
    (tmp_path / ".claude/skills/plane-tasks").mkdir(parents=True)
    (tmp_path / ".claude/skills/plane-tasks/SKILL.md").write_text("mine\n")
    installer["main"](["apply", str(tmp_path), "--no-key-prompt", "--force"])
    assert (tmp_path / ".github/workflows/plane-check.yml").read_text() != "mine: true\n"
    assert (tmp_path / ".claude/skills/plane-tasks/SKILL.md").read_text() != "mine\n"


def test_opt_out_keeps_an_existing_entry_through_revert(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_text('{"enabledMcpjsonServers": ["plane"]}')
    apply(tmp_path, preapprove=False)
    revert(tmp_path)
    assert json.loads((tmp_path / ".claude/settings.json").read_text()) == {
        "enabledMcpjsonServers": ["plane"]
    }


def serve(handler):
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize(
    "bad", ["/tools\nPLANE_ENABLED=true", "/tools\x00", "/tools\x1b[0m", "/t\r"]
)
def test_local_env_rejects_control_characters_in_toolchain(bad):
    with pytest.raises(ValueError, match="toolchain"):
        installer["local_env"](bad, {})
    assert "PLANE_TOOLCHAIN=/tools\n" in installer["local_env"]("/tools", {})


def hosted_install(path):
    """Turn a fresh install into one made by the hosted-OAuth release (PTC-75 to PTC-198)."""
    apply(path)
    mcp = path / ".mcp.json"
    data = json.loads(mcp.read_text())
    data["mcpServers"]["plane"] = installer["HOSTED_MCP_ENTRY"]
    mcp.write_text(json.dumps(data, indent=2) + "\n")
    codex = path / ".codex/config.toml"
    codex.write_text(
        codex.read_text().replace(installer["CODEX_BLOCK"], installer["HOSTED_CODEX_BLOCK"])
    )
    (path / "AGENTS.md").write_text(
        (path / "AGENTS.md")
        .read_text()
        .replace(installer["BLOCK"], (ROOT / "templates/project/AGENTS.md.v7").read_text())
    )
    (path / SKILL_PATH).write_text(known_skill_forms(SKILL_FIXTURES[8])[0])
    (path / ".agents/skills/plane-tasks/SKILL.md").write_text(
        known_skill_forms(SKILL_FIXTURES[8])[0]
    )


def test_hosted_install_is_reported_outdated_and_reverts_cleanly(tmp_path, capsys):
    hosted_install(tmp_path)
    capsys.readouterr()
    apply(tmp_path)
    out = capsys.readouterr().out
    hosted = [line for line in out.splitlines() if "hosted OAuth server" in line]
    assert len(hosted) == 2  # one per affected entry, not one per branch
    assert sorted(line.split(":")[0] for line in hosted) == [".codex/config.toml", ".mcp.json"]
    assert all("Run update to update this installation." in line for line in hosted)
    assert "Revert, then apply" not in out
    assert "skill is not the current version" in out
    assert "write-verification rule" in out
    revert(tmp_path)
    drop_kept(tmp_path)
    assert not [p for p in tmp_path.rglob("*") if ".git" not in p.parts and p.is_file()]


def test_revert_restores_a_project_with_the_hosted_entry_exactly(tmp_path):
    seed_project(tmp_path)
    before = snapshot(tmp_path)
    hosted_install(tmp_path)
    revert(tmp_path)
    drop_kept(tmp_path)
    assert snapshot(tmp_path) == before


def test_facade_starts_from_an_installed_project_with_plane_disabled(tmp_path):
    """Apply, start `.plane/plane.sh mcp` as a client would, list tools, revert: dir is clean."""
    import asyncio

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if not shutil.which("bash") or not shutil.which("uv"):
        pytest.skip("bash and uv required")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # noqa: S603, S607
    apply(tmp_path)
    after_apply = snapshot(tmp_path)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env.update(PLANE_ENABLED="false", PLANE_TOOLCHAIN=str(ROOT))
    entry = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["plane"]

    async def tools():
        params = StdioServerParameters(
            command=entry["command"], args=entry["args"], env=env, cwd=tmp_path
        )
        with (tmp_path / "facade.stderr").open("w") as err:
            async with (
                stdio_client(params, errlog=err) as streams,
                ClientSession(*streams) as session,
            ):
                await session.initialize()
                return {tool.name for tool in (await session.list_tools()).tools}

    assert {"task", "page", "comment", "relation", "raw"} <= asyncio.run(tools())
    (tmp_path / "facade.stderr").unlink()
    assert snapshot(tmp_path) == after_apply
    revert(tmp_path)
    drop_kept(tmp_path)
    assert not [p for p in tmp_path.rglob("*") if ".git" not in p.parts and p.is_file()]
