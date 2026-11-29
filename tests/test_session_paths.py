"""session.py: the main_checkout error path, shared_file containment and the main subcommands."""

import json
import runpy
import subprocess
from pathlib import Path

import pytest
from plane_toolchain import session as plane_session


def raising(error):
    def run(*args, **kwargs):
        raise error

    return run


@pytest.mark.parametrize(
    "error",
    [OSError("no git"), subprocess.CalledProcessError(128, ["git"])],
    ids=["git_missing", "not_a_repository"],
)
def test_main_checkout_error_means_no_main_checkout(tmp_path, monkeypatch, error):
    monkeypatch.setattr(plane_session.subprocess, "run", raising(error))
    assert plane_session.main_checkout(tmp_path) is None


def test_shared_file_accepts_a_regular_file_inside_main(tmp_path):
    (tmp_path / "config").mkdir()
    target = tmp_path / "config/local.env"
    target.write_text("A=1\n")
    assert plane_session.shared_file(tmp_path, "config/local.env") == [target]
    assert plane_session.shared_file(None, "config/local.env") == []
    assert plane_session.shared_file(tmp_path, "config/missing.env") == []


def test_shared_file_refuses_a_symlink_that_points_outside_main(tmp_path):
    main = tmp_path / "main"
    (main / "config").mkdir(parents=True)
    outside = tmp_path / "outside.env"
    outside.write_text("PLANE_ENABLED=true\n")
    (main / "config/local.env").symlink_to(outside)
    assert plane_session.shared_file(main, "config/local.env") == []


def test_shared_file_refuses_a_path_that_resolves_outside_main(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    (tmp_path / "outside.env").write_text("A=1\n")
    assert plane_session.shared_file(main, "../outside.env") == []


def run_main(monkeypatch, root, *argv, env=None):
    monkeypatch.setattr(plane_session, "ROOT", root)
    monkeypatch.setattr(plane_session.sys, "argv", ["session.py", *argv])
    for name in ("PLANE_ENABLED", "PLANE_MCP_URL", "PLANE_WORKSPACE", "PLANE_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    plane_session.main()


def checkout(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.env").write_text(
        "PLANE_ENABLED=true\nPLANE_WORKSPACE=acme\nPLANE_PROJECT=p1\n"
    )
    return tmp_path


def test_main_status_prints_the_switch(tmp_path, monkeypatch, capsys):
    run_main(monkeypatch, checkout(tmp_path), "status")
    assert capsys.readouterr().out == "enabled\n"


def test_main_connection_prints_nul_separated_values(tmp_path, monkeypatch, capsys):
    run_main(monkeypatch, checkout(tmp_path), "connection")
    out = capsys.readouterr()
    assert out.out == "PLANE_WORKSPACE=acme\0PLANE_PROJECT=p1\0"
    assert out.err == ""


def test_main_connection_warns_about_the_legacy_layout(tmp_path, monkeypatch, capsys):
    (tmp_path / ".plane").mkdir()
    (tmp_path / ".plane/local.env").write_text("PLANE_WORKSPACE=old\n")
    (tmp_path / ".plane/plane.sh").write_text("#!/bin/sh\n")
    run_main(monkeypatch, tmp_path, "connection")
    assert "deprecated" in capsys.readouterr().err


def test_main_main_prints_the_main_checkout_of_a_worktree(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(plane_session, "main_checkout", lambda root: Path("/main/checkout"))
    run_main(monkeypatch, tmp_path, "main", str(tmp_path))
    assert capsys.readouterr().out == "/main/checkout\n"


def test_main_main_exits_1_without_a_main_checkout(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(plane_session, "main_checkout", lambda root: None)
    with pytest.raises(SystemExit) as stop:
        run_main(monkeypatch, tmp_path, "main", str(tmp_path))
    assert stop.value.code == 1 and capsys.readouterr().out == ""


def test_main_without_arguments_emits_the_session_start_hook_json(tmp_path, monkeypatch, capsys):
    run_main(monkeypatch, checkout(tmp_path))
    payload = json.loads(capsys.readouterr().out)
    message = payload["systemMessage"]
    assert message.startswith("Plane: enabled")
    assert payload["hookSpecificOutput"] == {
        "hookEventName": "SessionStart",
        "additionalContext": message,
    }


def test_running_the_file_as_a_script_calls_main(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLANE_CONFIG_ROOT", str(checkout(tmp_path)))
    monkeypatch.delenv("PLANE_ENABLED", raising=False)
    monkeypatch.setattr("sys.argv", ["session.py", "status"])
    runpy.run_path(plane_session.__file__, run_name="__main__")
    assert capsys.readouterr().out == "enabled\n"
