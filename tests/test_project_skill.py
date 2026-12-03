"""The plane-tasks skill ships through the project installer (PTC-116)."""

import json
import re
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
installer = runpy.run_path(str(ROOT / "scripts/install_project.py"))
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


def test_skill_states_the_rules_it_ports():
    text = TEMPLATE.read_text()
    for needed in (
        "name: plane-tasks",
        "blocked-by",
        "intake update",
        "`issue` UUID",
        "attach_to_workitem",
        "description_html",
        "https://mcp.plane.so/http/mcp",
        "Plane-Tasks:",
        "column 0",
        "[A-Z][A-Z0-9]*-\\d+[A-Z]?",
        "duplicate_to",
        "declined",
        "awaiting-decision",
        "health check",
        "## Context",
        "## Scope",
        "## Acceptance",
        "never `none`",
        "workitem_relation list_definitions",
    ):
        assert needed in text, needed
    assert "remain unsupported" not in text


def test_skill_lean_reads_rules():
    text = TEMPLATE.read_text()
    section = text.split("## Lean reads", 1)[1].split("\n## ", 1)[0]
    for needed in (
        "`pql`",
        "`get_pql_reference`",
        "`fields`",
        "`count`",
        "`group_by`",
        "`per_page`",
        "`retrieve_by_identifier`",
        "`view`",
        "`page list`",
        "UI aid",
        "99%",
        "97%",
        "84%",
        # The examples beside each figure are the measured calls.
        '`fields="name,state"`',
        "`id,external_source,external_id`",
    ):
        assert needed in section, needed
    assert "synced" not in text.lower()


def test_skill_catalogues_every_hosted_tool():
    text = TEMPLATE.read_text()
    tools = (
        "collection customer customer_property customer_request cycle dashboard get_pql_reference "
        "initiative intake label member milestone module page project project_estimate release "
        "release_label release_tag state template view work_log workitem workitem_activity "
        "workitem_attachment workitem_comment workitem_link workitem_property workitem_relation "
        "workitem_subscriber workitem_type workspace"
    ).split()
    for tool in tools:
        assert f"- `{tool}` (" in text, tool


def test_skill_is_plane_cloud_only():
    text = TEMPLATE.read_text()
    assert "Plane Cloud only" in text
    assert "not for self-hosted Plane" in text
    for retired in ("ce_page", "ce_intake", "ce_workitem_relation", "Plane CE", "plane-mcp.sh"):
        assert retired not in text, retired


def test_skill_records_actual_start_and_finish_dates():
    text = TEMPLATE.read_text()
    lifecycle = text.split("## Lifecycle", 1)[1].split("\n## ", 1)[0]
    for needed in (
        "`start_date`",
        "agent or subagent",
        "`target_date`",
        "acceptance criteria are met",
        "YYYY-MM-DD",
    ):
        assert needed in lifecycle, needed


def test_skill_teaches_tool_arguments_agents_guessed_wrong():
    text = TEMPLATE.read_text()
    for needed in (
        "`state_id`",
        "`assignees__id`",
        "not PQL fields",
        "`duration` in minutes",
        "`estimate_point`",
        'cf["<property uuid>"]',
        "`add_ids`",
        "return nothing",
        "@[<user uuid>]",
        "`workitem_subscriber manage`",
        "Omit `project_id`",
        "`parent_id`",
        "`currentUser()`",
        "`isOverdue()`",
        "`dashboard get_charts`",
        "`transfer_workitems`",
    ):
        assert needed in text, needed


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
