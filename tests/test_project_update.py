"""`update` brings an earlier install up to the current files without a revert and apply cycle."""

import json
import tomllib
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert, update = installer["apply"], installer["revert"], installer["update"]
BLOCK = installer["BLOCK"]
RECEIPT = ".plane/install.json"
SKILL_PATHS = (".claude/skills/plane-tasks/SKILL.md", ".agents/skills/plane-tasks/SKILL.md")
SKILL_FIXTURES = [ROOT / f"tests/fixtures/plane-tasks-SKILL.md.v{n}" for n in range(20)]
EARLIER_BLOCKS = [earlier for earlier, _ in installer["EARLIER_BLOCKS"]]
SERVER = {"command": "bash", "args": [".plane/plane.sh", "mcp"]}
USER = {
    "AGENTS.md": "# Rules\n\nKeep tests green.\n",
    ".mcp.json": json.dumps({"mcpServers": {"other": {"command": "x"}}}, indent=2) + "\n",
    ".codex/config.toml": '[mcp_servers.other]\ncommand = "x"\n',
    ".grok/config.toml": '[mcp_servers.other]\ncommand = "y"\n',
    ".agents/mcp_config.json": json.dumps({"mcpServers": {"other": {"command": "z"}}}, indent=2)
    + "\n",
}


def snapshot(path):
    return {str(p.relative_to(path)): p.read_text() for p in sorted(path.rglob("*")) if p.is_file()}


def seed(path, files=USER):
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    return snapshot(path)


def project_with(tmp_path, files=USER):
    path = tmp_path / "project"
    path.mkdir()
    return path, seed(path, files)


def drop_kept(path):
    """Delete what revert leaves behind while the values file exists."""
    (path / "config/local.env").unlink()
    (path / "config/.gitignore").unlink(missing_ok=True)
    if (path / "config").is_dir() and not any((path / "config").iterdir()):
        (path / "config").rmdir()


def before_ptc_207(path, original):
    """Make an install look like one from before the Grok and Antigravity entries existed."""
    receipt = json.loads((path / RECEIPT).read_text())
    for rel in (".grok/config.toml", ".agents/mcp_config.json"):
        del receipt["entries"][rel]
        if rel in original:
            (path / rel).write_text(original[rel])
        else:
            (path / rel).unlink()
    receipt["directories"] = [d for d in receipt["directories"] if d != ".grok"]
    (path / RECEIPT).write_text(json.dumps(receipt, indent=2) + "\n")
    if (path / ".grok").is_dir() and not any((path / ".grok").iterdir()):
        (path / ".grok").rmdir()


def fresh(tmp_path, files=USER):
    expected = tmp_path / "expected"
    expected.mkdir()
    seed(expected, files)
    apply(expected)
    return snapshot(expected)


@pytest.mark.parametrize("fixture", SKILL_FIXTURES, ids=lambda p: p.name)
@pytest.mark.parametrize("crlf", [False, True])
def test_update_replaces_each_earlier_skill_and_revert_restores_the_original(
    tmp_path, fixture, crlf
):
    project, original = project_with(tmp_path)
    apply(project)
    text = fixture.read_text()
    for rel in SKILL_PATHS:
        (project / rel).write_bytes((text.replace("\n", "\r\n") if crlf else text).encode())
    update(project)
    current = installer["SKILL"].replace("\n", "\r\n" if crlf else "\n")
    for rel in SKILL_PATHS:
        assert (project / rel).read_bytes() == current.encode()
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_update_adds_the_section_files_to_a_single_file_skill_install(tmp_path, capsys):
    project, original = project_with(tmp_path)
    apply(project)
    receipt = json.loads((project / RECEIPT).read_text())
    sections = [rel for rel in installer["SKILL_PATHS"] if not rel.endswith("/SKILL.md")]
    for rel in sections:
        del receipt["entries"][rel]
        (project / rel).unlink()
    (project / RECEIPT).write_text(json.dumps(receipt, indent=2) + "\n")
    released = ROOT / "tests/fixtures/plane-tasks-SKILL.md.v15"
    for rel in SKILL_PATHS:
        (project / rel).write_text(released.read_text())
    capsys.readouterr()
    update(project)
    out = capsys.readouterr().out
    for rel in sections:
        assert f"Added {rel}" in out
        name = Path(rel).name
        assert (project / rel).read_text() == installer["SKILL_SECTIONS"][name]
    receipt = json.loads((project / RECEIPT).read_text())
    assert {rel: receipt["entries"][rel]["kind"] for rel in sections} == {
        rel: f"skill/{Path(rel).name}" for rel in sections
    }
    for rel in SKILL_PATHS:
        assert (project / rel).read_text() == installer["SKILL"]
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_skills_update_adds_the_section_files_to_a_single_file_skill_install(tmp_path, capsys):
    project, original = project_with(tmp_path)
    apply(project)
    receipt = json.loads((project / RECEIPT).read_text())
    sections = [rel for rel in installer["SKILL_PATHS"] if not rel.endswith("/SKILL.md")]
    for rel in sections:
        del receipt["entries"][rel]
        (project / rel).unlink()
    (project / RECEIPT).write_text(json.dumps(receipt, indent=2) + "\n")
    released = ROOT / "tests/fixtures/plane-tasks-SKILL.md.v15"
    for rel in SKILL_PATHS:
        (project / rel).write_text(released.read_text())
    mine = project / sections[0]
    mine.write_text("mine\n")
    capsys.readouterr()
    installer["skills"](project, "update")
    out = capsys.readouterr().out
    assert f"{sections[0]}: exists but is not recorded; left unchanged." in out
    assert mine.read_text() == "mine\n"
    receipt = json.loads((project / RECEIPT).read_text())
    for rel in sections[1:]:
        assert f"Added {rel}" in out
        assert (project / rel).read_text() == installer["SKILL_SECTIONS"][Path(rel).name]
        assert receipt["entries"][rel] == {"kind": f"skill/{Path(rel).name}", "created": True}
    assert sections[0] not in receipt["entries"]
    for rel in SKILL_PATHS:
        assert (project / rel).read_text() == installer["SKILL"]
    mine.unlink()
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


@pytest.mark.parametrize("command", ["update", "skills update"])
@pytest.mark.parametrize("crlf", [False, True])
@pytest.mark.parametrize("version", ["v0", "v1"])
def test_update_replaces_a_released_section_file_and_keeps_an_edited_one(
    tmp_path, capsys, command, crlf, version
):
    """lifecycle.md shipped in v0.22.0 and v0.29.0 with rules that kept finished work open."""
    project, original = project_with(tmp_path)
    apply(project)
    released = (ROOT / f"tests/fixtures/plane-tasks-lifecycle.md.{version}").read_text()
    released = released.replace("\n", "\r\n") if crlf else released
    copies = [rel for rel in installer["SKILL_PATHS"] if rel.endswith("/lifecycle.md")]
    unedited, edited = copies
    (project / unedited).write_bytes(released.encode())
    (project / edited).write_bytes((released + "My note.\n").encode())
    capsys.readouterr()
    if command == "update":
        update(project)
    else:
        installer["skills"](project, "update")
    current = installer["SKILL_SECTIONS"]["lifecycle.md"]
    assert (project / unedited).read_bytes() == current.replace(
        "\n", "\r\n" if crlf else "\n"
    ).encode()
    assert (project / edited).read_bytes() == (released + "My note.\n").encode()
    assert edited in capsys.readouterr().out
    (project / edited).write_text(current)
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_skills_uninstall_and_install_cover_every_skill_file(tmp_path):
    project, _ = project_with(tmp_path)
    apply(project)
    installer["skills"](project, "uninstall")
    for rel in installer["SKILL_PATHS"]:
        assert not (project / rel).exists(), rel
    assert not (project / ".claude/skills/plane-tasks").exists()
    installer["skills"](project, "install")
    receipt = json.loads((project / RECEIPT).read_text())
    for rel in installer["SKILL_PATHS"]:
        assert (project / rel).is_file(), rel
        assert rel in receipt["entries"], rel


def test_every_earlier_block_saved_beside_the_template_is_listed():
    saved = [p.read_text() for p in (ROOT / "templates/project").glob("AGENTS.md.*")]
    assert saved and set(saved) | {installer["LEGACY_BLOCK"]} == set(EARLIER_BLOCKS)


@pytest.mark.parametrize("earlier", EARLIER_BLOCKS)
def test_update_replaces_each_earlier_block_and_revert_restores_the_original(tmp_path, earlier):
    project, original = project_with(tmp_path)
    apply(project)
    agents = project / "AGENTS.md"
    agents.write_text(agents.read_text().replace(BLOCK, earlier))
    update(project)
    assert agents.read_text() == original["AGENTS.md"] + "\n" + BLOCK
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_update_upgrades_hosted_entries_to_the_local_facade(tmp_path):
    project, original = project_with(tmp_path)
    apply(project)
    mcp = json.loads((project / ".mcp.json").read_text())
    mcp["mcpServers"]["plane"] = installer["HOSTED_MCP_ENTRY"]
    (project / ".mcp.json").write_text(json.dumps(mcp, indent=2) + "\n")
    codex = project / ".codex/config.toml"
    codex.write_text(
        codex.read_text().replace(installer["CODEX_BLOCK"], installer["HOSTED_CODEX_BLOCK"])
    )
    update(project)
    assert json.loads((project / ".mcp.json").read_text())["mcpServers"]["plane"] == SERVER
    assert installer["CODEX_BLOCK"] in codex.read_text()
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_update_of_an_old_install_equals_a_fresh_install(tmp_path):
    project, original = project_with(tmp_path)
    apply(project)
    before_ptc_207(project, original)
    for rel in SKILL_PATHS:
        (project / rel).write_text(SKILL_FIXTURES[2].read_text())
    agents = project / "AGENTS.md"
    agents.write_text(agents.read_text().replace(BLOCK, installer["LEGACY_BLOCK"]))
    update(project)
    expected, now = fresh(tmp_path), snapshot(project)
    assert json.loads(now.pop(RECEIPT)) == json.loads(expected.pop(RECEIPT))
    assert now == expected
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_update_adds_clients_to_an_install_that_lacks_them(tmp_path, capsys):
    project, original = project_with(tmp_path, {"AGENTS.md": "# Rules\n"})
    apply(project)
    before_ptc_207(project, original)
    assert not (project / ".grok").exists()
    capsys.readouterr()
    update(project)
    out = capsys.readouterr().out
    assert "Added .grok/config.toml" in out and "Added .agents/mcp_config.json" in out
    grok = tomllib.loads((project / ".grok/config.toml").read_text())
    assert grok["mcp_servers"]["plane"] == SERVER
    antigravity = json.loads((project / ".agents/mcp_config.json").read_text())
    assert antigravity == {"mcpServers": {"plane": SERVER}}
    receipt = json.loads((project / RECEIPT).read_text())
    assert ".grok" in receipt["directories"]
    assert "pending" not in receipt and "done" not in receipt["entries"][".grok/config.toml"]
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_update_leaves_edited_files_alone_and_names_them(tmp_path, capsys):
    project, _ = project_with(tmp_path)
    apply(project)
    skill = project / SKILL_PATHS[0]
    skill.write_text(SKILL_FIXTURES[3].read_text() + "\nLocal rule.\n")
    agents = project / "AGENTS.md"
    agents.write_text(
        agents.read_text().replace(BLOCK, installer["LEGACY_BLOCK"].replace("Treat", "Regard"))
    )
    agents_text, skill_text = agents.read_text(), skill.read_text()
    capsys.readouterr()
    update(project)
    out = capsys.readouterr().out
    assert skill.read_text() == skill_text and agents.read_text() == agents_text
    assert f"{SKILL_PATHS[0]}: left unchanged" in out
    assert "AGENTS.md: left unchanged" in out and "revert and apply again" in out
    assert (project / SKILL_PATHS[1]).read_text() == installer["SKILL"]


def test_second_update_changes_nothing_and_says_so(tmp_path, capsys):
    project, original = project_with(tmp_path)
    apply(project)
    before_ptc_207(project, original)
    (project / SKILL_PATHS[0]).write_text(SKILL_FIXTURES[1].read_text())
    update(project)
    settled = snapshot(project)
    capsys.readouterr()
    update(project)
    assert snapshot(project) == settled
    assert "already up to date; nothing changed" in capsys.readouterr().out


def test_update_never_touches_local_values_or_the_encrypted_key(tmp_path):
    project, _ = project_with(tmp_path, {})
    apply(project, {"PLANE_WORKSPACE": "demo"})
    (project / SKILL_PATHS[0]).write_text(SKILL_FIXTURES[1].read_text())
    (project / "config/plane.enc.env").write_text("ciphertext\n")
    values = (project / "config/local.env").read_text()
    update(project)
    assert (project / "config/local.env").read_text() == values
    assert (project / "config/plane.enc.env").read_text() == "ciphertext\n"


def test_update_refuses_without_a_receipt(tmp_path):
    with pytest.raises(ValueError, match="run apply first"):
        update(tmp_path)


def test_update_does_not_replace_a_plane_entry_the_project_already_has(tmp_path, capsys):
    project, original = project_with(tmp_path, {})
    apply(project)
    receipt = json.loads((project / RECEIPT).read_text())
    del receipt["entries"][".agents/mcp_config.json"]
    (project / RECEIPT).write_text(json.dumps(receipt, indent=2) + "\n")
    own = '{"mcpServers": {"plane": {"url": "https://example.org/mcp"}}}\n'
    (project / ".agents/mcp_config.json").write_text(own)
    capsys.readouterr()
    update(project)
    assert (project / ".agents/mcp_config.json").read_text() == own
    assert ".agents/mcp_config.json: not added" in capsys.readouterr().out


def test_apply_writes_grok_and_antigravity_entries_and_revert_removes_them(tmp_path):
    project, original = project_with(tmp_path)
    apply(project)
    assert tomllib.loads((project / ".grok/config.toml").read_text())["mcp_servers"]["other"]
    assert json.loads((project / ".agents/mcp_config.json").read_text())["mcpServers"] == {
        "other": {"command": "z"},
        "plane": SERVER,
    }
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_apply_creates_and_revert_removes_clean_grok_and_antigravity_files(tmp_path):
    project, original = project_with(tmp_path, {})
    apply(project)
    assert (project / ".grok/config.toml").is_file()
    assert (project / ".agents/mcp_config.json").is_file()
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original
    assert not (project / ".grok").exists()


def test_apply_writes_grok_and_antigravity_entries_and_revert_restores_user_content(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    original = seed(project)
    apply(project)
    grok = tomllib.loads((project / ".grok/config.toml").read_text())["mcp_servers"]
    assert set(grok) == {"other", "plane"}
    servers = json.loads((project / ".agents/mcp_config.json").read_text())["mcpServers"]
    assert servers["plane"] == {"command": "bash", "args": [".plane/plane.sh", "mcp"]}
    assert "other" in servers
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_apply_creates_and_revert_removes_grok_and_antigravity_files(tmp_path):
    apply(tmp_path)
    assert (tmp_path / ".grok/config.toml").is_file()
    assert (tmp_path / ".agents/mcp_config.json").is_file()
    revert(tmp_path)
    assert not (tmp_path / ".grok").exists()
    assert not (tmp_path / ".agents").exists()
