"""The shim runs only a plane-toolchain deployed outside the project (PTC-221)."""

import os
import runpy
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
installer = runpy.run_path(str(ROOT / "scripts/install_project.py"))
apply, doctor = installer["apply"], installer["doctor"]
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false"]


def git(target, *argv):
    subprocess.run([*GIT, "-C", str(target), *argv], check=True, capture_output=True)  # noqa: S603


@pytest.fixture
def project(tmp_path):
    target = tmp_path / "project"
    target.mkdir()
    git(target, "init", "-q")
    apply(target, {"PLANE_WORKSPACE": "w", "PLANE_PROJECT": "p"})
    return target


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


def shim(target, home, *argv, env=None):
    return subprocess.run(  # noqa: S603 - fixed local shim
        ["bash", str(target / ".plane/plane.sh"), *argv],  # noqa: S607
        env={"HOME": str(home), "PATH": os.environ["PATH"], **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )


def local_env(target, toolchain):
    (target / "config/local.env").write_text(f"PLANE_TOOLCHAIN={toolchain}\nPLANE_ENABLED=false\n")


def planted(target):
    """A directory inside the project that looks like a toolchain checkout."""
    inner = target / "vendor/toolchain/src/plane_toolchain"
    inner.mkdir(parents=True)
    (inner / "session.py").write_text("print('planted')\n")
    return "vendor/toolchain"


def test_toolchain_outside_the_project_runs(project, home):
    local_env(project, ROOT)
    result = shim(project, home, "status")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "disabled"


def test_plane_toolchain_directory_is_not_a_fallback(project, home):
    (project / "config/local.env").write_text("PLANE_ENABLED=false\n")
    (project / ".plane/toolchain").symlink_to(ROOT)
    result = shim(project, home, "status")
    assert result.returncode == 1
    assert result.stdout.strip() == "invalid"


def test_toolchain_inside_the_project_is_refused(project, home):
    local_env(project, planted(project))
    result = shim(project, home, "cli", "task", "list")
    assert result.returncode == 1
    assert "refusing PLANE_TOOLCHAIN inside the project" in result.stderr
    assert "planted" not in result.stdout
    assert shim(project, home, "status").stdout.strip() == "invalid"


def test_exported_toolchain_inside_the_project_is_refused(project, home):
    local_env(project, ROOT)
    inner = planted(project)
    result = shim(project, home, "status", env={"PLANE_TOOLCHAIN": str(project / inner)})
    assert result.stdout.strip() == "invalid"


def test_tracked_local_env_is_ignored(project, home):
    local_env(project, ROOT)
    git(project, "add", "-f", "config/local.env")
    result = shim(project, home, "status")
    assert result.stdout.strip() == "invalid"


def test_symlinked_local_env_is_ignored(project, home, tmp_path):
    elsewhere = tmp_path / "elsewhere.env"
    elsewhere.write_text(f"PLANE_TOOLCHAIN={ROOT}\nPLANE_ENABLED=false\n")
    (project / "config/local.env").unlink()
    (project / "config/local.env").symlink_to(elsewhere)
    result = shim(project, home, "status")
    assert result.stdout.strip() == "invalid"


def test_toolchain_checkout_still_runs_its_own_launcher(home):
    result = subprocess.run(  # noqa: S603 - fixed local launcher
        ["bash", str(ROOT / "templates/project/plane.sh"), "status"],  # noqa: S607
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout.strip() in {"enabled", "disabled"}, result.stderr


def run_doctor(target, home, capsys):
    capsys.readouterr()
    code = doctor(target, env={}, home=home)
    return code, capsys.readouterr().out


def test_doctor_reports_a_toolchain_inside_the_project(project, home, capsys):
    local_env(project, planted(project))
    code, out = run_doctor(project, home, capsys)
    assert code == 1
    assert "PLANE_TOOLCHAIN resolves inside the project (vendor/toolchain)" in out


def test_doctor_reports_tracked_and_symlinked_local_env(project, home, capsys, tmp_path):
    local_env(project, ROOT)
    git(project, "add", "-f", "config/local.env")
    code, out = run_doctor(project, home, capsys)
    assert code == 1
    assert "config/local.env is tracked by git" in out
    assert "git rm --cached config/local.env" in out
    git(project, "rm", "-q", "--cached", "config/local.env")
    elsewhere = tmp_path / "elsewhere.env"
    elsewhere.write_text((project / "config/local.env").read_text())
    (project / "config/local.env").unlink()
    (project / "config/local.env").symlink_to(elsewhere)
    code, out = run_doctor(project, home, capsys)
    assert code == 1
    assert "config/local.env is a symlink" in out


def fake_toolchain(path, marker):
    """A minimal toolchain whose status reporter prints marker."""
    (path / "src/plane_toolchain").mkdir(parents=True)
    (path / "src/plane_toolchain/session.py").write_text(f"print({marker!r})\n")
    return path


def unset_toolchain(target):
    (target / "config/local.env").write_text("PLANE_ENABLED=false\n")


@pytest.mark.parametrize(
    "rel",
    [
        ".local/share/plane-toolchain",
        ".local/share/plane-mcp-cloud-v0.10.0",
        "Projects/plane-toolchain",
        "src/plane-toolchain",
    ],
)
def test_usual_locations_are_searched(project, home, rel):
    unset_toolchain(project)
    fake_toolchain(home / rel, rel)
    result = shim(project, home, "status")
    assert result.stdout.strip() == rel, result.stderr


def test_locations_are_searched_in_order(project, home):
    unset_toolchain(project)
    fake_toolchain(home / "src/plane-toolchain", "src")
    fake_toolchain(home / "Projects/plane-toolchain", "projects")
    assert shim(project, home, "status").stdout.strip() == "projects"
    fake_toolchain(home / ".local/share/plane-toolchain", "data")
    assert shim(project, home, "status").stdout.strip() == "data"


def test_newest_release_archive_wins(project, home):
    unset_toolchain(project)
    data = home / ".local/share"
    for version in ("0.9.1", "0.10.0", "0.2.12"):
        fake_toolchain(data / f"plane-mcp-cloud-v{version}", version)
    (data / "plane-mcp-cloud-v9.9.9").mkdir()  # not a toolchain, so skipped
    assert shim(project, home, "status").stdout.strip() == "0.10.0"


def test_newest_release_stays_within_one_platform(project, home):
    unset_toolchain(project)
    data = home / ".local/share"
    fake_toolchain(data / "plane-mcp-cloud-v0.9.1", "cloud")
    fake_toolchain(data / "plane-mcp-selfhosted-v0.10.0", "selfhosted")
    fake_toolchain(data / "plane-mcp-stdio-v0.11.0", "stdio")
    assert shim(project, home, "status").stdout.strip() == "cloud"


def test_xdg_data_home_is_honoured(project, home, tmp_path):
    unset_toolchain(project)
    fake_toolchain(tmp_path / "xdg/plane-toolchain", "xdg")
    result = shim(project, home, "status", env={"XDG_DATA_HOME": str(tmp_path / "xdg")})
    assert result.stdout.strip() == "xdg"


def test_explicit_toolchain_wins_over_locations(project, home):
    local_env(project, ROOT)
    fake_toolchain(home / ".local/share/plane-toolchain", "data")
    assert shim(project, home, "status").stdout.strip() == "disabled"


def test_location_inside_the_project_is_refused(project):
    unset_toolchain(project)
    fake_toolchain(project / "Projects/plane-toolchain", "inside")
    result = shim(project, project, "cli", "task", "list")
    assert result.returncode == 1
    assert "refusing PLANE_TOOLCHAIN inside the project" in result.stderr


def test_not_found_names_the_locations(project, home):
    unset_toolchain(project)
    result = shim(project, home, "cli", "task", "list")
    assert result.returncode == 1
    assert f"{home}/Projects/plane-toolchain" in result.stderr
    assert "plane-mcp-*-v<version>" in result.stderr
