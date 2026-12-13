"""apply and update deploy a versioned toolchain copy into the data directory (PTC-247)."""

# The subprocesses run the repository's own installer and shim with fixed arguments.
# ruff: noqa: S603
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
apply, revert, update = installer["apply"], installer["revert"], installer["update"]
release_files, release_key = installer["release_files"], installer["release_key"]
NAME = installer["release_name"]("cloud")


def data_directory():
    return Path(os.environ["XDG_DATA_HOME"])


def project(tmp_path, name="project"):
    path = tmp_path / name
    path.mkdir()
    return path


def shim_message(target, tmp_path):
    """The shim's session message with no PLANE_TOOLCHAIN set and an empty home."""
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env["HOME"] = str(home)
    done = subprocess.run(
        [bash, str(target / ".plane/plane.sh"), "session"],
        env=env,
        cwd=target,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["systemMessage"]


def test_apply_from_a_clone_deploys_a_versioned_copy_the_shim_runs(tmp_path):
    target = project(tmp_path)
    apply(target)
    copy = data_directory() / NAME
    files = release_files()
    assert sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()) == files
    assert "pyproject.toml" in files
    assert "uv.lock" in files
    assert not (copy / ".git").exists()
    assert (copy / "scripts/plane_install/release.py").is_file()
    assert copy.stat().st_mode & 0o755 == 0o755
    assert "PLANE_TOOLCHAIN" not in (target / "config/local.env").read_text()
    assert "Plane: disabled" in shim_message(target, tmp_path)


def test_apply_from_an_extracted_release_deploys_the_same_copy(tmp_path):
    extracted = tmp_path / "extracted" / "plane-mcp-cloud-source"
    for rel in release_files():
        (extracted / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, extracted / rel)
    assert not (extracted / ".git").exists()
    target = project(tmp_path)
    done = subprocess.run(
        [sys.executable, "-I", str(extracted / "scripts/install_project.py"), "apply", str(target)],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PLANE_TOOLCHAIN": ""},
    )
    assert done.returncode == 0, done.stdout + done.stderr
    copy = data_directory() / NAME
    assert sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()) == (
        release_files()
    )
    assert "Plane: disabled" in shim_message(target, tmp_path)


def test_apply_reuses_an_identical_copy(tmp_path):
    apply(project(tmp_path, "one"))
    copy = data_directory() / NAME
    marker = copy / "NOTE"
    marker.write_text("kept")
    apply(project(tmp_path, "two"))
    assert marker.read_text() == "kept"


def test_apply_refuses_a_differing_copy_and_leaves_both_alone(tmp_path):
    apply(project(tmp_path, "one"))
    copy = data_directory() / NAME
    (copy / "README.md").write_text("a development clone\n")
    target = project(tmp_path, "two")
    with pytest.raises(ValueError, match="different content"):
        apply(target)
    assert (copy / "README.md").read_text() == "a development clone\n"
    assert not (target / ".plane").exists()
    assert list(target.iterdir()) == []


def test_replace_toolchain_replaces_a_differing_copy(tmp_path):
    apply(project(tmp_path, "one"))
    copy = data_directory() / NAME
    (copy / "README.md").write_text("a development clone\n")
    (copy / "stale.txt").write_text("old")
    apply(project(tmp_path, "two"), replace_toolchain=True)
    assert (copy / "README.md").read_bytes() == (ROOT / "README.md").read_bytes()
    assert not (copy / "stale.txt").exists()
    assert sorted(p.name for p in data_directory().iterdir()) == [NAME]


def test_an_interrupted_copy_leaves_no_release_for_the_shim(tmp_path, monkeypatch):
    real = shutil.copyfile
    copied = []

    def failing(source, destination, **kwargs):
        if len(copied) == 3:
            raise OSError("disk full")
        copied.append(destination)
        return real(source, destination, **kwargs)

    target = project(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(installer["deploy"].__globals__["shutil"], "copyfile", failing)
        with pytest.raises(OSError, match="disk full"):
            apply(target)
    assert copied
    assert list(data_directory().iterdir()) == []
    assert list(target.iterdir()) == []
    apply(target)
    assert sorted(p.name for p in data_directory().iterdir()) == [NAME]


def test_a_failed_replace_keeps_the_existing_copy(tmp_path, monkeypatch):
    apply(project(tmp_path, "one"))
    copy = data_directory() / NAME
    (copy / "README.md").write_text("mine\n")

    def failing(source, destination, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(installer["deploy"].__globals__["shutil"], "copyfile", failing)
    with pytest.raises(OSError, match="disk full"):
        apply(project(tmp_path, "two"), replace_toolchain=True)
    assert (copy / "README.md").read_text() == "mine\n"
    assert [p.name for p in data_directory().iterdir()] == [NAME]


def test_apply_refuses_a_data_directory_inside_the_project(tmp_path, monkeypatch):
    target = project(tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(target / "share"))
    with pytest.raises(ValueError, match="inside the project"):
        apply(target)
    assert list(target.iterdir()) == []


def test_update_deploys_a_missing_copy_and_refuses_a_differing_one(tmp_path):
    target = project(tmp_path)
    apply(target)
    copy = data_directory() / NAME
    shutil.rmtree(copy)
    update(target)
    assert copy.is_dir()
    (copy / "README.md").write_text("changed\n")
    with pytest.raises(ValueError, match="different content"):
        update(target)
    update(target, replace_toolchain=True)
    assert (copy / "README.md").read_bytes() == (ROOT / "README.md").read_bytes()


def test_update_of_a_selfhosted_install_deploys_the_selfhosted_copy(tmp_path):
    target = project(tmp_path)
    url = "https://plane.example.org/mcp"
    (target / ".mcp.json").write_text(json.dumps({"mcpServers": {"plane": {"url": url}}}))
    (target / ".codex").mkdir()
    (target / ".codex/config.toml").write_text(f'[mcp_servers.plane]\nurl = "{url}"\n')
    apply(target, platform="selfhosted")
    selfhosted = data_directory() / installer["release_name"]("selfhosted")
    shutil.rmtree(selfhosted)
    update(target)
    assert selfhosted.is_dir()
    assert not (data_directory() / NAME).exists()


def test_revert_leaves_the_deployed_copy_in_place(tmp_path):
    target = project(tmp_path)
    apply(target)
    revert(target)
    assert (data_directory() / NAME / "src/plane_toolchain/session.py").is_file()


def test_the_command_line_accepts_replace_toolchain(tmp_path, capsys):
    apply(project(tmp_path, "one"))
    (data_directory() / NAME / "README.md").write_text("changed\n")
    target = project(tmp_path, "two")
    with pytest.raises(SystemExit, match="different content"):
        installer["main"](["apply", str(target), "--no-key-prompt"])
    installer["main"](["apply", str(target), "--no-key-prompt", "--replace-toolchain"])
    assert (target / ".plane/install.json").is_file()


def fake_release(directory, platform, version):
    release = directory / f"plane-mcp-{platform}-v{version}"
    (release / "src/plane_toolchain").mkdir(parents=True)
    (release / "src/plane_toolchain/session.py").write_text("")
    return release


def test_versions_order_numerically():
    keys = [release_key(f"plane-mcp-cloud-v{v}") for v in ("0.9.0", "0.10.0", "0.2.12", "1.0.0")]
    assert sorted(keys) == [(0, 2, 12), (0, 9, 0), (0, 10, 0), (1, 0, 0)]


def test_the_shim_picks_the_numerically_newest_release(tmp_path):
    data = data_directory()
    for version in ("0.9.0", "0.10.0", "0.2.12"):
        fake_release(data, "cloud", version)
    home = tmp_path / "home"
    resolved = installer["resolve_without_pin"]({"XDG_DATA_HOME": str(data)}, home)
    assert resolved[0].name == "plane-mcp-cloud-v0.10.0"
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    target = project(tmp_path)
    apply(target, toolchain=None)
    # The shim must agree: its session reader runs from the newest release, whose session.py
    # prints a marker.
    (data / "plane-mcp-cloud-v0.10.0/src/plane_toolchain/session.py").write_text(
        'print(\'{"systemMessage": "ran 0.10.0"}\')\n'
    )
    (data / "plane-mcp-cloud-v0.9.0/src/plane_toolchain/session.py").write_text(
        'print(\'{"systemMessage": "ran 0.9.0"}\')\n'
    )
    shutil.rmtree(data / NAME)
    assert shim_message(target, tmp_path) == "ran 0.10.0"


def test_doctor_reports_which_toolchain_the_shim_resolves(tmp_path, capsys):
    target = project(tmp_path)
    apply(target)
    env = {"XDG_DATA_HOME": str(data_directory())}
    home = tmp_path / "home"
    home.mkdir()
    capsys.readouterr()
    installer["doctor"](target, env=env, home=home)
    out = capsys.readouterr().out
    assert f"info: Toolchain: {data_directory() / NAME}, found as the newest cloud release" in out
    assert "No conflicting Plane configuration found." in out
    shutil.rmtree(data_directory() / NAME)
    capsys.readouterr()
    assert installer["doctor"](target, env=env, home=home) == 1
    assert "no toolchain is deployed" in capsys.readouterr().out


def fake_mise(tmp_path, monkeypatch, status=0):
    """Put a mise on PATH that records its arguments and directory, and return the record."""
    record = tmp_path / "mise-calls"
    directory = tmp_path / "fake-bin"
    directory.mkdir()
    script = directory / "mise"
    script.write_text(
        f"#!/bin/sh\nprintf '%s|%s\\n' \"$PWD\" \"$*\" >> '{record}'\n"
        f"echo 'refused by policy' >&2\nexit {status}\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")
    return record


def test_apply_trusts_the_mise_configuration_of_a_new_copy(tmp_path, monkeypatch, capsys):
    record = fake_mise(tmp_path, monkeypatch)
    apply(project(tmp_path))
    copy = (data_directory() / NAME).resolve()
    assert record.read_text().splitlines() == [f"{copy}|trust --quiet {copy / 'mise.toml'}"]
    assert "mise" not in capsys.readouterr().out


def test_apply_and_update_trust_a_reused_copy(tmp_path, monkeypatch):
    target = project(tmp_path, "one")
    apply(target)
    record = fake_mise(tmp_path, monkeypatch)
    apply(project(tmp_path, "two"))
    update(target)
    copy = (data_directory() / NAME).resolve()
    assert record.read_text().splitlines() == [f"{copy}|trust --quiet {copy / 'mise.toml'}"] * 2


def test_a_toolchain_that_runs_from_its_deployed_directory_is_trusted(tmp_path, monkeypatch):
    record = fake_mise(tmp_path, monkeypatch)
    monkeypatch.setitem(installer["deploy"].__globals__, "place", lambda *a, **k: ROOT)
    assert installer["deploy"]("cloud", project(tmp_path)) == ROOT
    assert record.read_text().splitlines() == [f"{ROOT}|trust --quiet {ROOT / 'mise.toml'}"]


def test_apply_succeeds_without_mise(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(installer["trust"].__globals__["shutil"], "which", lambda name: None)
    target = project(tmp_path)
    apply(target)
    assert (data_directory() / NAME).is_dir()
    assert (target / ".plane/plane.sh").is_file()
    assert "mise" not in capsys.readouterr().out


def test_a_failed_mise_trust_is_reported_and_does_not_stop_apply(tmp_path, monkeypatch, capsys):
    fake_mise(tmp_path, monkeypatch, status=1)
    target = project(tmp_path)
    apply(target)
    copy = data_directory() / NAME
    assert (target / ".plane/plane.sh").is_file()
    assert f"mise trust failed in {copy}: refused by policy" in capsys.readouterr().out


def test_a_mise_trust_that_hangs_is_reported_and_does_not_stop_apply(tmp_path, monkeypatch, capsys):
    record = fake_mise(tmp_path, monkeypatch)
    script = tmp_path / "fake-bin/mise"
    script.write_text(f"#!/bin/sh\necho started >> '{record}'\nexec sleep 30\n")
    monkeypatch.setitem(installer["trust"].__globals__, "TRUST_TIMEOUT", 0.5)
    target = project(tmp_path)
    apply(target)
    assert record.read_text() == "started\n"
    assert (target / ".plane/plane.sh").is_file()
    assert "mise trust did not finish" in capsys.readouterr().out
