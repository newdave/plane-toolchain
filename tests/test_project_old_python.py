"""The shim and the release scripts explain an old python3 in one line instead of a traceback."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "templates/project/plane.sh"
NEED = "needs Python 3.11 or newer"


@pytest.fixture
def old_path(tmp_path):
    """A PATH whose python3 reports Python 3.9, ahead of the real one."""
    if not shutil.which("bash"):
        pytest.skip("bash unavailable")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "python3").write_text("#!/bin/sh\nexit 1\n")
    (fake / "python3").chmod(0o755)
    return f"{fake}{os.pathsep}{os.environ['PATH']}"


def run(args, path, **kwargs):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env["PATH"] = path
    return subprocess.run(  # noqa: S603 - fixed local scripts
        args, env=env, cwd=ROOT, capture_output=True, text=True, check=False, **kwargs
    )


def test_session_reports_an_old_python_as_invalid_without_a_traceback(old_path):
    done = run(["bash", str(SHIM), "session"], old_path)
    assert done.returncode == 0, done.stderr
    assert NEED in json.loads(done.stdout)["systemMessage"]
    assert "Traceback" not in done.stdout + done.stderr


@pytest.mark.parametrize("verb", [["status"], ["doctor"], ["skills", "install"], ["cli", "x"]])
def test_other_shim_verbs_stop_with_one_line(old_path, verb):
    done = run(["bash", str(SHIM), *verb], old_path)
    assert done.returncode == 1
    assert NEED in done.stderr
    assert len(done.stderr.strip().splitlines()) == 1


def test_release_build_script_stops_on_an_old_python(old_path, tmp_path):
    done = run(
        ["bash", str(ROOT / "scripts/build-release-archives.sh"), str(tmp_path / "o")], old_path
    )
    assert done.returncode == 1
    assert NEED in done.stderr


def test_session_module_imports_on_older_annotations():
    assert (
        "from __future__ import annotations"
        in (ROOT / "src/plane_toolchain/session.py").read_text()
    )
