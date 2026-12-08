"""Owner tasks preserve existing or subsequently changed workflow files."""

import runpy
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/github_examples.py"
install = runpy.run_path(str(SCRIPT))["install"]


def test_apply_idempotent_revert_and_preserve_unrelated(tmp_path):
    directory = tmp_path / ".github/workflows"
    directory.mkdir(parents=True)
    unrelated = directory / "ci.yml"
    unrelated.write_text("keep")
    install("apply", tmp_path)
    install("apply", tmp_path)
    assert len(list(directory.glob("plane-*.yml"))) == 4
    install("revert", tmp_path)
    assert not list(directory.glob("plane-*.yml"))
    assert unrelated.read_text() == "keep"


def test_existing_and_changed_files_never_overwritten_or_removed(tmp_path):
    directory = tmp_path / ".github/workflows"
    directory.mkdir(parents=True)
    path = directory / "plane-check.yml"
    path.write_text("user work")
    with pytest.raises(ValueError, match="exists"):
        install("apply", tmp_path)
    assert path.read_text() == "user work"
    path.unlink()
    install("apply", tmp_path)
    path.write_text("user edited")
    with pytest.raises(ValueError, match="changed"):
        install("revert", tmp_path)
    assert path.read_text() == "user edited"
    assert len(list(directory.glob("plane-*.yml"))) == 4


def test_a_directory_that_resolves_outside_the_target_is_refused(tmp_path):
    contained = runpy.run_path(str(SCRIPT))["contained"]
    real = tmp_path / "real"
    real.mkdir()
    (real / "file").write_text("x")
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="outside"):
        contained(link, Path("file"))


def test_stage_reports_an_unsafe_temporary_file(tmp_path, monkeypatch):
    module = runpy.run_path(str(SCRIPT))

    def refuse(*args):
        raise OSError("denied")

    monkeypatch.setitem(module["os"].__dict__, "open", refuse)
    with pytest.raises(ValueError, match="temporary file"):
        module["stage"](tmp_path / ".x.tmp", b"data")


def test_apply_refuses_files_changed_since_the_receipt(tmp_path):
    install("apply", tmp_path)
    (tmp_path / ".github/workflows/plane-check.yml").write_text("user edited")
    with pytest.raises(ValueError, match="Installed files changed"):
        install("apply", tmp_path)


def test_revert_without_a_receipt_removes_nothing(tmp_path, capsys):
    install("revert", tmp_path)
    assert "nothing removed" in capsys.readouterr().out


@pytest.mark.parametrize("receipt", ["{}", '{"unknown.yml": "0"}'])
def test_revert_refuses_an_invalid_receipt(tmp_path, receipt):
    path = tmp_path / ".agent-state/plane-toolchain/workflows.json"
    path.parent.mkdir(parents=True)
    path.write_text(receipt)
    with pytest.raises(ValueError, match="Invalid installation receipt"):
        install("revert", tmp_path)


def test_unknown_operation_is_refused(tmp_path):
    with pytest.raises(ValueError, match="apply or revert"):
        install("upgrade", tmp_path)


def test_command_line_needs_an_operation_and_a_target(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["github_examples.py"])
    with pytest.raises(SystemExit, match="Expected apply/revert"):
        runpy.run_path(str(SCRIPT), run_name="__main__")


def test_command_line_installs_into_the_target(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["github_examples.py", "apply", str(tmp_path)])
    runpy.run_path(str(SCRIPT), run_name="__main__")
    assert "Installed 4 workflow examples" in capsys.readouterr().out
