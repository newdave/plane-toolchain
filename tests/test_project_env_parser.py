"""One env-file normaliser: session.py, the installer and the shim read a line the same way (PTC-243)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
installer = load_installer()

from plane_toolchain.session import assignments, unread_lines  # noqa: E402

# (line, value every reader must get, or None when no reader may read the line). The toolchain value is a path that exists in the test.
CASES = [
    ("PLANE_TOOLCHAIN=../tc", "../tc"),
    ("PLANE_TOOLCHAIN='../tc'", "../tc"),
    ('PLANE_TOOLCHAIN="../tc"', "../tc"),
    ("export PLANE_TOOLCHAIN=../tc", "../tc"),
    ("  PLANE_TOOLCHAIN=../tc", "../tc"),
    ('\texport   PLANE_TOOLCHAIN="../tc"', "../tc"),
    ("PLANE_TOOLCHAIN=../tc # comment", "../tc"),
    ('PLANE_TOOLCHAIN="../tc"   ', "../tc"),
    ("PLANE_TOOLCHAIN=../tc   ", "../tc"),
    # One pair only: a doubled pair keeps the inner one, so the path does not exist.
    ("PLANE_TOOLCHAIN=\"'../tc'\"", "'../tc'"),
    ('PLANE_TOOLCHAIN="../tc', None),
    ("PLANE_TOOLCHAIN='../tc", None),
    ("PLANE_TOOLCHAIN=\"../tc'", None),
    ('PLANE_TOOLCHAIN="../tc #1"', None),
    ('PLANE_TOOLCHAIN="', None),
    # A malformed line does not replace an earlier valid one.
    ('PLANE_TOOLCHAIN=../tc\nPLANE_TOOLCHAIN="../other', "../tc"),
    ("PLANE_TOOLCHAIN=../other\nPLANE_TOOLCHAIN=../tc", "../tc"),
]


@pytest.mark.parametrize(("line", "value"), CASES)
def test_every_parser_reads_the_line_the_same_way(line, value, tmp_path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    expected = {} if value is None else {"PLANE_TOOLCHAIN": value}
    assert dict(assignments(line + "\n", ("PLANE_TOOLCHAIN",))) == expected
    assert installer["env_values"](line + "\n") == expected

    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    (project / ".plane").mkdir()
    shutil.copy(ROOT / "templates/project/plane.sh", project / ".plane/plane.sh")
    shutil.copytree(ROOT / "templates/project/lib", project / ".plane/lib")
    toolchain = tmp_path / "tc/src/plane_toolchain"
    toolchain.mkdir(parents=True)
    shutil.copy(ROOT / "src/plane_toolchain/session.py", toolchain / "session.py")
    (project / "config/local.env").write_text(line + "\nPLANE_ENABLED=false\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "XDG_"))}
    env["HOME"] = str(tmp_path / "home")  # no deployed release to fall back to
    done = subprocess.run(  # noqa: S603 - fixed local shim
        [bash, str(project / ".plane/plane.sh"), "session"],
        env=env,
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    message = json.loads(done.stdout)["systemMessage"]
    assert ("invalid" not in message) == (value == "../tc"), message


@pytest.mark.parametrize("path", ["../My #1/tc", '"../tc', "'../tc'", "../tc ", " ../tc"])
def test_a_toolchain_path_the_readers_would_change_is_refused(path):
    with pytest.raises(ValueError, match="toolchain: .* cannot be read back"):
        installer["local_env"](path, {})


@pytest.mark.parametrize("path", ["../tc", "../my tc", "../My#1/tc", "../it's/tc"])
def test_a_written_toolchain_path_is_read_back_unchanged(path):
    text = installer["local_env"](path, {})
    assert installer["env_values"](text)["PLANE_TOOLCHAIN"] == path


def test_doctor_helper_flags_lines_the_readers_do_not_read():
    text = (
        "PLANE_WORKSPACE=ok\n"
        "PLANE_PROJECT = spaced\n"
        'PLANE_TOOLCHAIN="unpaired\n'
        "export PLANE_ENABLED=true\n"
        "# PLANE_NOTE = comment\n"
    )
    assert unread_lines(text) == [(2, "PLANE_PROJECT"), (3, "PLANE_TOOLCHAIN")]
