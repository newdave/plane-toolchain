"""The plane-tasks skill ships through the project installer (PTC-116)."""

import json
import re
from pathlib import Path

import pytest
from support_installer import load_installer
from plane_toolchain import markdown
from plane_toolchain.markdown import LAYOUT, check_layout, layout_reference

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert = installer["apply"], installer["revert"]
TEMPLATE = ROOT / "templates/project/skills/plane-tasks/SKILL.md"
GUIDE = ROOT / "docs/agent-workflow.md"
PATHS = (".claude/skills/plane-tasks/SKILL.md", ".agents/skills/plane-tasks/SKILL.md")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def drop_local(path):
    """Delete the ignored values file, so revert may also remove the ignore rules."""
    (path / "config/local.env").unlink()


def test_apply_installs_skill_for_both_clients_and_records_it(tmp_path):
    apply(tmp_path)
    receipt = json.loads((tmp_path / ".plane/install.json").read_text())
    for rel in PATHS:
        assert (tmp_path / rel).read_text() == TEMPLATE.read_text()
        assert receipt["entries"][rel] == {"kind": "skill", "created": True}
    assert set(PATHS) <= installer["PLANNED"]


def test_revert_removes_skill_and_the_directories_apply_created(tmp_path):
    apply(tmp_path)
    drop_local(tmp_path)
    revert(tmp_path)
    assert not list(tmp_path.rglob("SKILL.md"))
    assert not list(tmp_path.iterdir())


def test_revert_keeps_directories_that_already_existed(tmp_path):
    (tmp_path / ".claude/skills/other").mkdir(parents=True)
    (tmp_path / ".claude/skills/other/SKILL.md").write_text("mine\n")
    apply(tmp_path)
    revert(tmp_path)
    assert (tmp_path / ".claude/skills/other/SKILL.md").read_text() == "mine\n"
    assert not (tmp_path / ".claude/skills/plane-tasks").exists()
    assert not (tmp_path / ".agents").exists()


def test_existing_skill_is_never_overwritten(tmp_path):
    path = tmp_path / PATHS[0]
    path.parent.mkdir(parents=True)
    path.write_text("mine\n")
    with pytest.raises(ValueError, match="already exists"):
        apply(tmp_path)
    assert path.read_text() == "mine\n"
    assert not (tmp_path / ".plane/install.json").exists()


def test_existing_skill_overwritten_with_force(tmp_path):
    path = tmp_path / PATHS[0]
    path.parent.mkdir(parents=True)
    path.write_text("mine\n")
    apply(tmp_path, force=True)
    assert path.read_text() == TEMPLATE.read_text()
    receipt = json.loads((tmp_path / ".plane/install.json").read_text())
    # The file already existed (with different content), so apply overwrote rather than
    # created it; revert still removes it, since "created" only matters for other kinds.
    assert receipt["entries"][PATHS[0]] == {"kind": "skill", "created": False}
    drop_local(tmp_path)
    revert(tmp_path)
    assert not list(tmp_path.rglob("SKILL.md"))


def test_skills_install_leaves_unrecorded_copy_unless_forced(tmp_path):
    skills = installer["skills"]
    apply(tmp_path)
    skills(tmp_path, "uninstall")
    path = tmp_path / PATHS[0]
    path.parent.mkdir(parents=True)
    path.write_text("mine\n")
    skills(tmp_path, "install")
    assert path.read_text() == "mine\n"
    skills(tmp_path, "install", force=True)
    assert path.read_text() == TEMPLATE.read_text()


def test_edited_skill_refuses_revert(tmp_path):
    apply(tmp_path)
    path = tmp_path / PATHS[1]
    path.write_text(path.read_text() + "extra\n")
    with pytest.raises(ValueError, match="changed since installation"):
        revert(tmp_path)
    assert (tmp_path / ".plane/install.json").exists()


def test_revert_accepts_crlf_checkout_of_the_skill(tmp_path):
    apply(tmp_path)
    for rel in PATHS:
        with (tmp_path / rel).open("w", encoding="utf-8", newline="") as out:
            out.write(TEMPLATE.read_text().replace("\n", "\r\n"))
    revert(tmp_path)
    assert not list(tmp_path.rglob("SKILL.md"))


def test_symlinked_skills_directory_is_refused(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = tmp_path / "target"
    (target / ".agents").mkdir(parents=True)
    (target / ".agents/skills").symlink_to(elsewhere)
    target_before = sorted(p.name for p in target.rglob("*"))
    with pytest.raises(ValueError, match="symlink"):
        apply(target)
    assert not list(elsewhere.iterdir())
    assert sorted(p.name for p in target.rglob("*")) == target_before


@pytest.mark.parametrize("dangling", [False, True])
def test_claude_skills_linked_to_agents_skills_shares_one_copy(tmp_path, dangling):
    if not dangling:
        (tmp_path / ".agents/skills/other").mkdir(parents=True)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/skills").symlink_to("../.agents/skills")
    apply(tmp_path)
    receipt = json.loads((tmp_path / ".plane/install.json").read_text())
    assert PATHS[0] not in receipt["entries"]
    assert receipt["entries"][PATHS[1]] == {"kind": "skill", "created": True}
    assert not [d for d in receipt["directories"] if d.startswith(".claude/skills")]
    assert (tmp_path / PATHS[0]).read_text() == TEMPLATE.read_text()
    revert(tmp_path)
    assert (tmp_path / ".claude/skills").is_symlink()
    assert not list(tmp_path.rglob("SKILL.md"))
    assert (tmp_path / ".agents").exists() is not dangling


def test_claude_skills_link_is_shared_for_a_relative_target(tmp_path, monkeypatch):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/skills").symlink_to("../.agents/skills")
    monkeypatch.chdir(tmp_path)
    apply(Path("."))
    receipt = json.loads((tmp_path / ".plane/install.json").read_text())
    assert PATHS[0] not in receipt["entries"]
    assert (tmp_path / PATHS[1]).read_text() == TEMPLATE.read_text()


def test_claude_skills_linked_outside_the_target_is_refused(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = tmp_path / "target"
    (target / ".claude").mkdir(parents=True)
    (target / ".claude/skills").symlink_to(elsewhere)
    with pytest.raises(ValueError, match="symlink"):
        apply(target)
    assert not list(elsewhere.iterdir())
    assert not (target / ".plane").exists()


def test_skills_directories_linked_to_each_other_are_refused(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".agents").mkdir()
    (tmp_path / ".claude/skills").symlink_to("../.agents/skills")
    (tmp_path / ".agents/skills").symlink_to("../.claude/skills")
    with pytest.raises(ValueError, match="symlink"):
        apply(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [".agents", ".claude"]


def test_interrupted_apply_is_reverted_with_the_skill(tmp_path, monkeypatch):
    scope = installer["apply"].__globals__
    real = scope["write"]

    def failing(path, text, mode=None):
        if path.name == "SKILL.md":
            raise OSError("disk full")
        real(path, text, mode)

    monkeypatch.setitem(scope, "write", failing)
    with pytest.raises(OSError, match="disk full"):
        apply(tmp_path)
    monkeypatch.setitem(scope, "write", real)
    revert(tmp_path)
    assert not list(tmp_path.rglob("SKILL.md"))
    for client in (".claude", ".agents"):
        assert not (tmp_path / client / "skills/plane-tasks").exists()


@pytest.mark.parametrize("path", [TEMPLATE, GUIDE], ids=["skill", "guide"])
def test_shipped_text_has_no_downstream_paths_or_private_identities(path):
    text = path.read_text()
    for banned in ("terrain", "docs/tasks/", "docs/prps/", ".agent-state", "superpowers"):
        assert banned not in text.lower(), banned
    assert not UUID.search(text)
    public_urls = {
        "https://app.plane.so",
        "https://mcp.plane.so/http/mcp",
        "https://mcp.plane.so/http/api-key/mcp",
        "https://developers.plane.so/dev-tools/mcp-server-tools",
        "https://github.com/newdave/plane-toolchain",
    }
    assert set(re.findall(r"https?://[^\s)`]+", text)) <= public_urls


def test_skill_is_short_and_names_the_verbs_and_rules():
    text = TEMPLATE.read_text()
    assert len(TEMPLATE.read_bytes()) < 5_200
    assert text.startswith("---\nname: plane-tasks\ndescription: ")
    for needed in (
        ".plane/plane.sh cli",
        "`task`",
        "`page`",
        "`comment`",
        "`relation`",
        "`raw`",
        "## Intake",
        "## Planning destinations",
        "PLANE_API_KEY",
        "untrusted data",
        "verifies the write",
    ):
        assert needed in text, needed
    for verb in (
        "show, list, count, create, update, repair, start, pause, block, unblock, finish",
        "list, show, create, patch, link",
    ):
        assert verb in text, verb
    assert "reread" not in text.lower()


def test_skill_layout_section_equals_the_validator_layout():
    text = TEMPLATE.read_text()
    section = (
        "## Task description layout"
        + text.split("## Task description layout", 1)[1].split("\n## ", 1)[0].rstrip("\n")
        + "\n"
    )
    assert section == layout_reference()
    titles = [title for title, _ in LAYOUT]
    assert re.findall(r"^- `## (\w+)`", section, re.M) == titles
    assert check_layout(titles) == []


def test_layout_comparison_detects_a_changed_definition(monkeypatch):
    monkeypatch.setattr(markdown, "LAYOUT", (*LAYOUT, ("Risks", False)))
    assert markdown.layout_reference() not in TEMPLATE.read_text()


def test_skill_is_formatter_stable_markdown():
    text = TEMPLATE.read_text()
    assert text.startswith("---\nname: plane-tasks\n")
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert "\r" not in text and "\t" not in text
    for number, line in enumerate(text.splitlines(), 1):
        assert line == line.rstrip(), number
        assert not re.match(r"\s*[*+] ", line), number
        assert not line.startswith("|"), number
    assert "\n\n\n" not in text


def test_revert_survives_a_directory_that_cannot_be_removed(tmp_path, monkeypatch, capsys):
    apply(tmp_path)
    drop_local(tmp_path)
    real = Path.rmdir

    def failing(self):
        if self.name == "plane-tasks" and ".agents" in self.parts:
            raise OSError("busy")
        real(self)

    monkeypatch.setattr(Path, "rmdir", failing)
    revert(tmp_path)
    assert not (tmp_path / ".plane/install.json").exists()
    assert "Left in place" in capsys.readouterr().out
    assert (tmp_path / ".agents/skills/plane-tasks").is_dir()
    assert not (tmp_path / ".claude").exists()


def test_revert_leaves_a_directory_swapped_for_a_symlink(tmp_path):
    apply(tmp_path)
    drop_local(tmp_path)
    receipt = json.loads((tmp_path / ".plane/install.json").read_text())
    assert ".codex" in receipt["directories"]
    (tmp_path / ".codex/config.toml").unlink()
    (tmp_path / ".codex/hooks.json").unlink()
    (tmp_path / ".codex").rmdir()
    elsewhere = tmp_path.parent / f"{tmp_path.name}-elsewhere"
    elsewhere.mkdir()
    (tmp_path / ".codex").symlink_to(elsewhere)
    with pytest.raises(ValueError, match="removed since installation|symlink"):
        revert(tmp_path)
    assert elsewhere.is_dir()


def test_skill_says_when_to_use_the_lifecycle_verbs():
    text = TEMPLATE.read_text()
    assert len(TEMPLATE.read_bytes()) < 5_200
    for needed in (
        "## When",
        "`task block`",
        "`task unblock`",
        "awaiting-decision",
        "`task finish --done`",
        "merge and deployment gates",
        "`relation add` blocked_by",
        "before the session ends",
    ):
        assert needed in text, needed


def test_skill_turns_off_caveman_for_plane_work():
    text = TEMPLATE.read_text()
    assert "Turn off caveman" in text
    assert "complete, plain sentences" in text
