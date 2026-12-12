"""An interrupted `update` can be finished by running update again, or reverted (PTC-222)."""

import json
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert, update = installer["apply"], installer["revert"], installer["update"]
skills, doctor = installer["skills"], installer["doctor"]
RECEIPT = ".plane/install.json"
SKILL_PATHS = installer["SKILL_PATHS"]
OLD_SKILL = (ROOT / "tests/fixtures/plane-tasks-SKILL.md.v2").read_text()
USER = {
    "AGENTS.md": "# Rules\n\nKeep tests green.\n",
    ".mcp.json": json.dumps({"mcpServers": {"other": {"command": "x"}}}, indent=2) + "\n",
    ".codex/config.toml": '[mcp_servers.other]\ncommand = "x"\n',
}


def snapshot(path):
    return {str(p.relative_to(path)): p.read_text() for p in sorted(path.rglob("*")) if p.is_file()}


def old_install(path):
    """An install from before the Grok and Antigravity entries, with an earlier single-file skill."""
    path.mkdir()
    for rel, text in USER.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    original = snapshot(path)
    apply(path)
    receipt = json.loads((path / RECEIPT).read_text())
    sections = [rel for rel in SKILL_PATHS if not rel.endswith("/SKILL.md")]
    for rel in (".grok/config.toml", ".agents/mcp_config.json", *sections):
        del receipt["entries"][rel]
        (path / rel).unlink()
    receipt["directories"] = [d for d in receipt["directories"] if d != ".grok"]
    (path / RECEIPT).write_text(json.dumps(receipt, indent=2) + "\n")
    (path / ".grok").rmdir()
    for rel in SKILL_PATHS:
        if rel.endswith("/SKILL.md"):
            (path / rel).write_text(OLD_SKILL)
    return original


def drop_kept(path):
    (path / "config/local.env").unlink()
    (path / "config/.gitignore").unlink(missing_ok=True)
    if (path / "config").is_dir() and not any((path / "config").iterdir()):
        (path / "config").rmdir()


def writes_in_an_update(tmp_path):
    """How many writes a complete update of an old install makes."""
    path = tmp_path / "count"
    old_install(path)
    calls = []
    real = update.__globals__["write"]

    def counting(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    update.__globals__["write"] = counting
    try:
        update(path)
    finally:
        update.__globals__["write"] = real
    return len(calls)


def crash_after(monkeypatch, count):
    """Make the installer's write fail after count successful writes."""
    real = update.__globals__["write"]
    done = []

    def failing(*args, **kwargs):
        if len(done) == count:
            raise OSError("simulated crash")
        done.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setitem(update.__globals__, "write", failing)


def expected_after_update(tmp_path):
    path = tmp_path / "expected"
    old_install(path)
    update(path)
    return snapshot(path)


# An update of the old install writes 44 times: the files, plus the receipt after each added
# file (the nine skill section files per client among them). Each crash point is tested.
WRITES = 44


@pytest.fixture(params=range(1, WRITES))
def crashed(request, tmp_path, monkeypatch):
    """An old install whose update stopped after request.param writes."""
    total = writes_in_an_update(tmp_path)
    if request.param >= total:
        pytest.skip(f"update makes only {total} writes")
    project = tmp_path / "project"
    original = old_install(project)
    with monkeypatch.context() as patch:
        crash_after(patch, request.param)
        with pytest.raises(OSError, match="simulated crash"):
            update(project)
    return project, original


def test_an_update_writes_enough_to_cover_every_crash_point(tmp_path):
    assert writes_in_an_update(tmp_path) <= WRITES


def test_running_update_again_finishes_an_interrupted_update(crashed, tmp_path, capsys):
    project, original = crashed
    pending = json.loads((project / RECEIPT).read_text()).get("pending") is True
    capsys.readouterr()
    update(project)
    assert ("Finishing an interrupted update" in capsys.readouterr().out) == pending
    now, expected = snapshot(project), expected_after_update(tmp_path)
    assert json.loads(now.pop(RECEIPT)) == json.loads(expected.pop(RECEIPT))
    assert now == expected
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


def test_an_interrupted_update_reverts_exactly(crashed):
    project, original = crashed
    revert(project)
    drop_kept(project)
    assert snapshot(project) == original


@pytest.mark.parametrize("command", ["apply", "skills", "doctor"])
def test_other_commands_point_at_update_after_an_interrupted_one(crashed, command, capsys):
    project, _ = crashed
    if json.loads((project / RECEIPT).read_text()).get("pending") is not True:
        pytest.skip("the crash came after the receipt was finished")
    hint = "An update was interrupted; run update again to finish it"
    if command == "apply":
        with pytest.raises(ValueError, match=hint):
            apply(project)
    elif command == "skills":
        with pytest.raises(ValueError, match=hint):
            skills(project, "update")
    else:
        capsys.readouterr()
        assert doctor(project, env={}, home=project) == 1
        assert hint in capsys.readouterr().out


def test_interrupted_update_keeps_an_edited_file_untouched(tmp_path, monkeypatch, capsys):
    project = tmp_path / "project"
    old_install(project)
    agents = project / "AGENTS.md"
    agents.write_text(agents.read_text().replace("Plane", "Plane (edited)", 1))
    edited = agents.read_text()
    with monkeypatch.context() as patch:
        crash_after(patch, 2)
        with pytest.raises(OSError, match="simulated crash"):
            update(project)
    update(project)
    assert agents.read_text() == edited
    assert "AGENTS.md" in capsys.readouterr().out
    assert json.loads((project / RECEIPT).read_text()).get("pending") is None
