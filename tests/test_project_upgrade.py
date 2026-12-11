"""A new release's facade starts under the previous release's shim, before update runs (PTC-323).

Extracting a release archive changes the toolchain every applied project resolves at once, while
each project's .plane/plane.sh stays the earlier text until update.sh runs there. The fixture is
the v0.15.0 shim exactly as that release shipped it; its digest is the one the installer records
as a known earlier version, which proves it is the real text.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
OLD_SHIM = ROOT / "tests/fixtures/plane.sh.v0.15.0"
installer = load_installer()
PROJECT = "00000000-0000-4000-8000-000000000323"
KEY = "plane_api_UPGRADEKEY323"

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="bash unavailable")

# Runs the real facade module, from this checkout, in the environment the shim built. Only the
# server is replaced, so the start-up checks run unchanged and nothing reaches the network.
STUB = """
import json, os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
import plane_toolchain.facade as facade

def server(core):
    class Server:
        def run(self):
            values = core.environment()
            with open(os.environ["FAKE_OUT"], "w") as out:
                json.dump({"project": values["PLANE_PROJECT"]}, out)
    return Server()

facade.create_server = server
sys.exit(facade.main([]))
"""

UV = """#!/bin/sh
[ "$*" = "run --locked python -m plane_toolchain.facade" ] || exit 9
exec "$FAKE_PYTHON" -I "$FAKE_STUB"
"""


def start(tmp_path, shim_text, project=PROJECT, **extra):
    target = tmp_path / "project"
    target.mkdir()
    installer["apply"](target)
    shim = target / ".plane/plane.sh"
    shim.write_text(shim_text)
    shim.chmod(0o755)
    local = target / "config/local.env"
    local.write_text(
        local.read_text()
        + "PLANE_WORKSPACE=acme\n"
        + (f"PLANE_PROJECT={project}\n" if project else "")
    )
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "uv").write_text(UV)
    (fake / "uv").chmod(0o755 | stat.S_IXUSR)
    (fake / "stub.py").write_text(STUB)
    out = fake / "out.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "SOPS_", "XDG_"))}
    env.update(
        PATH=f"{fake}:{os.environ['PATH']}",
        HOME=str(fake / "home"),
        FAKE_PYTHON=sys.executable,
        FAKE_STUB=str(fake / "stub.py"),
        FAKE_OUT=str(out),
        PLANE_TOOLCHAIN=str(ROOT),
        PLANE_ENABLED="true",
        PLANE_API_KEY=KEY,
    )
    env.update(extra)
    result = subprocess.run(  # noqa: S603
        ["bash", str(shim), "mcp"],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert KEY not in result.stdout + result.stderr
    return target, result, json.loads(out.read_text()) if out.exists() else None


def test_the_fixture_is_the_released_v0_15_0_shim():
    digest = installer["shim_digest"](OLD_SHIM.read_text())
    assert digest in installer["KNOWN_SHIM_SHA256"]
    assert "PLANE_PROJECT" not in OLD_SHIM.read_text()


def test_the_current_facade_starts_under_the_previous_release_shim(tmp_path, capsys):
    target, result, seen = start(tmp_path, OLD_SHIM.read_text())
    assert result.returncode == 0, result.stderr
    assert seen == {"project": PROJECT}
    # The project still runs an outdated shim, and doctor still says to update it.
    capsys.readouterr()
    home = tmp_path / "home"
    home.mkdir()
    assert installer["doctor"](target, env={"PLANE_TOOLCHAIN": str(ROOT)}, home=home) == 1
    problems = [
        line for line in capsys.readouterr().out.splitlines() if line.startswith("problem:")
    ]
    assert len(problems) == 1, problems
    assert "shim is not the current version. Run update" in problems[0]


def test_an_empty_exported_project_does_not_hide_the_file_value_under_the_old_shim(tmp_path):
    _, result, seen = start(tmp_path, OLD_SHIM.read_text(), PLANE_PROJECT="")
    assert result.returncode == 0, result.stderr
    assert seen == {"project": PROJECT}


def test_the_current_shim_still_starts_the_current_facade(tmp_path):
    _, result, seen = start(tmp_path, installer["SHIM"])
    assert result.returncode == 0, result.stderr
    assert seen == {"project": PROJECT}


def test_the_old_shim_without_a_project_still_refuses_to_start(tmp_path):
    _, result, seen = start(tmp_path, OLD_SHIM.read_text(), project=None)
    assert result.returncode == 1
    assert "PLANE_PROJECT must be set in the facade's environment" in result.stderr
    assert seen is None
