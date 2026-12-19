"""The launcher's sourced helpers, and the installer handling of them (PTC-377).

`.plane/plane.sh` only dispatches. Toolchain discovery, the tracked-file check for local.env,
newest-release selection and the API-key lookup live in `.plane/lib/*.sh`, which the launcher
sources. Each helper is exercised here on its own, in a fresh bash, with the inputs the launcher
would have set; the installer tests then cover apply, update from v0.23.0, revert and doctor.
"""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "templates/project/lib"
OLD_SHIM = ROOT / "tests/fixtures/plane.sh.v0.23.0"
installer = load_installer()
apply, revert, update, doctor = (installer[n] for n in ("apply", "revert", "update", "doctor"))
HELPER_FILES = ("key.sh", "localenv.sh", "release.sh", "toolchain.sh")
KEY = "plane_api_HELPERKEY377"

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="bash unavailable")


def bash(script, cwd, env=None, **extra):
    """Run a bash snippet that has sourced the helpers it names; return the finished process."""
    full = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "SOPS_", "XDG_"))}
    full.update(env or {})
    full.update(extra)
    return subprocess.run(  # noqa: S603 - fixed local helpers
        ["bash", "-c", "set -euo pipefail\n" + script],  # noqa: S607
        cwd=cwd,
        env=full,
        capture_output=True,
        text=True,
        check=False,
    )


def sourced(*names):
    return "".join(f'. "{LIB}/{name}.sh"\n' for name in names)


def git(cwd, *args):
    subprocess.run(  # noqa: S603 - fixed argv in a temporary repository
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_every_helper_is_a_separate_file_the_installer_knows():
    assert sorted(p.name for p in LIB.glob("*.sh")) == sorted(HELPER_FILES)
    assert set(installer["HELPERS"]) == set(HELPER_FILES)


def test_the_launcher_keeps_no_feature_logic():
    text = (ROOT / "templates/project/plane.sh").read_text()
    assert len(text.splitlines()) < 200
    for word in ("sops decrypt", "ls-files", "plane-mcp-", "newer()"):
        assert word not in text


# localenv.sh


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    (path / "config").mkdir(parents=True)
    git(path, "init", "-q", "-b", "main", "--template=")
    return path


def test_an_untracked_regular_file_may_name_the_toolchain(repo):
    file = repo / "config/local.env"
    file.write_text("PLANE_TOOLCHAIN=/x\n")
    done = bash(sourced("localenv") + f'plane_untracked "{repo}" "{file}"', repo)
    assert done.returncode == 0, done.stderr


def test_a_tracked_local_env_is_refused(repo):
    file = repo / "config/local.env"
    file.write_text("PLANE_TOOLCHAIN=/x\n")
    git(repo, "add", "-f", "config/local.env")
    done = bash(sourced("localenv") + f'plane_untracked "{repo}" "{file}"', repo)
    assert done.returncode == 1


def test_a_symlinked_or_missing_local_env_is_refused(repo, tmp_path):
    real = tmp_path / "real.env"
    real.write_text("PLANE_TOOLCHAIN=/x\n")
    (repo / "config/local.env").symlink_to(real)
    for file in (repo / "config/local.env", repo / "config/absent.env"):
        done = bash(sourced("localenv") + f'plane_untracked "{repo}" "{file}"', repo)
        assert done.returncode == 1


@pytest.mark.parametrize("rel", ["config", ".plane"])
@pytest.mark.parametrize("inside", [True, False])
def test_a_local_env_behind_a_linked_directory_is_refused(repo, tmp_path, rel, inside):
    target = (repo if inside else tmp_path) / "elsewhere"
    target.mkdir()
    (target / "local.env").write_text("PLANE_TOOLCHAIN=/x\n")
    if rel == "config":
        (repo / rel).rmdir()
    (repo / rel).symlink_to(target)
    script = f'root="{repo}" toolchain=""; plane_find_local_env; plane_read_toolchain; echo "[$toolchain]"'
    done = bash(sourced("localenv") + script, repo)
    assert done.stdout == "[]\n", done.stderr


def test_a_checkout_reached_through_a_link_may_name_the_toolchain(repo, tmp_path):
    (repo / "config/local.env").write_text("PLANE_TOOLCHAIN=/x\n")
    link = tmp_path / "link"
    link.symlink_to(repo)
    script = f'root="{link}" toolchain=""; plane_find_local_env; plane_read_toolchain; echo "[$toolchain]"'
    done = bash(sourced("localenv") + script, link)
    assert done.stdout == "[/x]\n", done.stderr


def test_a_git_failure_counts_as_tracked_inside_a_checkout(repo, tmp_path):
    file = repo / "config/local.env"
    file.write_text("PLANE_TOOLCHAIN=/x\n")
    # Git status 128 (dubious ownership, a damaged repository) is neither tracked nor untracked.
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nexit 128\n")
    (fake / "git").chmod(0o755 | stat.S_IXUSR)
    path = f"{fake}:{os.environ['PATH']}"
    done = bash(sourced("localenv") + f'plane_untracked "{repo}" "{file}"', repo, PATH=path)
    assert done.returncode == 1


def test_outside_a_checkout_the_file_is_untracked(tmp_path):
    (tmp_path / "config").mkdir()
    file = tmp_path / "config/local.env"
    file.write_text("PLANE_TOOLCHAIN=/x\n")
    done = bash(sourced("localenv") + f'plane_untracked "{tmp_path}" "{file}"', tmp_path)
    assert done.returncode == 0, done.stderr


def read_toolchain(repo, line, preset=""):
    (repo / "config/local.env").write_text(line + "\n")
    script = (
        sourced("localenv")
        + f'root="{repo}"\ntoolchain="{preset}"\nplane_find_local_env\nplane_read_toolchain\n'
        + 'printf "%s|%s" "$toolchain" "$base"'
    )
    done = bash(script, repo)
    assert done.returncode == 0, done.stderr
    return done.stdout.split("|")


def test_the_toolchain_line_is_parsed_not_sourced(repo, tmp_path):
    marker = tmp_path / "ran"
    value, base = read_toolchain(repo, f"PLANE_TOOLCHAIN=$(touch {marker})")
    assert not marker.exists()
    assert value.endswith(f"$(touch {marker})")
    assert base == str(repo.resolve()) or base == str(repo)


@pytest.mark.parametrize(
    "line",
    [
        "PLANE_TOOLCHAIN=../tc",
        'export PLANE_TOOLCHAIN="../tc"',
        "  PLANE_TOOLCHAIN='../tc'  # note",
    ],
)
def test_a_relative_toolchain_is_resolved_against_the_checkout_holding_the_file(repo, line):
    value, base = read_toolchain(repo, line)
    assert value == f"{base}/../tc"


def test_an_exported_toolchain_wins_over_the_file(repo):
    value, _ = read_toolchain(repo, "PLANE_TOOLCHAIN=/from-file", preset="/exported")
    assert value == "/exported"


def test_a_tracked_file_cannot_name_the_toolchain(repo):
    (repo / "config/local.env").write_text("PLANE_TOOLCHAIN=/from-tracked-file\n")
    git(repo, "add", "-f", "config/local.env")
    script = (
        sourced("localenv")
        + f'root="{repo}"\ntoolchain=""\nplane_find_local_env\nplane_read_toolchain\n'
        + 'printf "%s" "$toolchain"'
    )
    assert bash(script, repo).stdout == ""


# release.sh


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [("0.10.0", "0.9.9", 0), ("0.9.9", "0.10.0", 1), ("1.0", "1.0.0", 1), ("2", "1.9.9", 0)],
)
def test_newer_compares_dotted_versions_numerically(tmp_path, a, b, expected):
    done = bash(sourced("release") + f"plane_newer {a} {b}", tmp_path)
    assert done.returncode == expected, done.stderr


def release(data, flavour, version):
    session = data / f"plane-mcp-{flavour}-v{version}/src/plane_toolchain/session.py"
    session.parent.mkdir(parents=True)
    session.write_text("")
    return session.parents[2]


def newest(data):
    done = bash(sourced("release") + f'plane_newest_release "{data}"', data)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_newest_release_of_the_first_platform_with_one_wins(tmp_path):
    release(tmp_path, "selfhosted", "9.0.0")
    old = release(tmp_path, "cloud", "0.9.0")
    new = release(tmp_path, "cloud", "0.10.0")
    assert newest(tmp_path) == str(new)
    assert str(old) != newest(tmp_path)


def test_a_platform_is_chosen_before_a_newer_version_of_a_later_one(tmp_path):
    cloud = release(tmp_path, "cloud", "0.1.0")
    release(tmp_path, "stdio", "5.0.0")
    assert newest(tmp_path) == str(cloud)


def test_an_unextracted_or_absent_release_gives_nothing(tmp_path):
    (tmp_path / "plane-mcp-cloud-v1.0.0").mkdir()
    assert newest(tmp_path) == ""


# toolchain.sh


def find(project, toolchain, data, home, main="", inplace=""):
    script = (
        sourced("release", "toolchain")
        + f'root="{project}"\nmain="{main}"\ninplace="{inplace}"\ntoolchain="{toolchain}"\n'
        + "plane_find_toolchain\n"
        + 'printf "%s\\n%s\\n%s" "$toolchain" "$missing" "$session"'
    )
    done = bash(script, project, XDG_DATA_HOME=str(data), HOME=str(home))
    assert done.returncode == 0, done.stderr
    return done.stdout.split("\n")


def tree(path):
    session = path / "src/plane_toolchain/session.py"
    session.parent.mkdir(parents=True)
    session.write_text("")
    return path


def test_the_deployed_copy_is_found_when_nothing_pins_a_toolchain(tmp_path):
    project, home = tmp_path / "project", tmp_path / "home"
    project.mkdir()
    deployed = tree(tmp_path / "data/plane-toolchain")
    toolchain, _, session = find(project, "", tmp_path / "data", home)
    assert toolchain == str(deployed)
    assert session == f"{deployed}/src/plane_toolchain/session.py"


def test_nothing_found_names_every_location_searched(tmp_path):
    project, home = tmp_path / "project", tmp_path / "home"
    project.mkdir()
    toolchain, missing, session = find(project, "", tmp_path / "data", home)
    assert toolchain == ""
    assert missing.startswith("plane-toolchain not found; set PLANE_TOOLCHAIN in config/local.env")
    assert f"{tmp_path}/data/plane-mcp-*-v<version>" in missing
    assert session == "/nonexistent/src/plane_toolchain/session.py"


def test_a_toolchain_inside_the_project_is_refused(tmp_path):
    project = tmp_path / "project"
    inside = tree(project / "vendor/plane-toolchain")
    toolchain, missing, session = find(project, str(inside), tmp_path / "data", tmp_path / "home")
    assert toolchain == ""
    assert missing.startswith("refusing PLANE_TOOLCHAIN inside the project (")
    assert session.startswith("/nonexistent/")


def test_a_toolchain_inside_the_main_checkout_is_refused_from_a_worktree(tmp_path):
    main, project = tmp_path / "main", tmp_path / "linked"
    project.mkdir()
    inside = tree(main / "tc")
    toolchain, missing, _ = find(project, str(inside), tmp_path / "data", tmp_path / "h", str(main))
    assert toolchain == "" and "refusing PLANE_TOOLCHAIN" in missing


def test_the_toolchain_checkout_running_in_place_is_not_refused(tmp_path):
    project = tree(tmp_path / "checkout")
    toolchain, _, _ = find(project, str(project), tmp_path / "data", tmp_path / "h", inplace="1")
    assert toolchain == str(project)


# key.sh


def fake_sops(tmp_path, body):
    """A sops stand-in that logs its calls and prints `body` as the decrypted file."""
    fake = tmp_path / "fake"
    fake.mkdir(exist_ok=True)
    (fake / "sops").write_text(
        '#!/bin/sh\necho "$@" >>"$FAKE_DIR/sops-calls"\n'
        f'echo "SOPS_AGE_KEY_FILE=${{SOPS_AGE_KEY_FILE:-unset}}" >>"$FAKE_DIR/sops-calls"\nprintf "%s\\n" "{body}"\n'
    )
    (fake / "sops").chmod(0o755 | stat.S_IXUSR)
    return fake


def find_key(tmp_path, fake, project, **env):
    script = (
        sourced("key")
        + f'root="{project}"\nmain=""\n'
        + "if plane_find_key; then echo found >&2; else echo missing >&2; fi\n"
        + 'printf "%s" "${PLANE_API_KEY:-}" >"$FAKE_DIR/key-seen"\n'
        + 'printf "%s\\n" "${candidates[@]:-}" "${tried[@]:-}" >"$FAKE_DIR/lists"\n'
    )
    return bash(
        script,
        tmp_path,
        PATH=f"{fake}:{os.environ['PATH']}",
        FAKE_DIR=str(fake),
        HOME=str(tmp_path / "home"),
        **env,
    )


def test_the_environment_key_wins_and_sops_is_not_run(tmp_path):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    (project / "config/plane.enc.env").write_text("ENC")
    fake = fake_sops(tmp_path, f"PLANE_API_KEY={KEY}")
    done = find_key(tmp_path, fake, project, PLANE_API_KEY="from-env")
    assert done.stderr.strip() == "found"
    assert (fake / "key-seen").read_text() == "from-env"
    assert not (fake / "sops-calls").exists()


def test_sops_supplies_the_key_without_printing_it(tmp_path):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    (project / "config/plane.enc.env").write_text("ENC")
    age = tmp_path / "age.txt"
    age.write_text("AGE-SECRET-KEY-X\n")
    fake = fake_sops(tmp_path, f"OTHER=1\nPLANE_API_KEY={KEY}")
    done = find_key(tmp_path, fake, project, SOPS_AGE_KEY_FILE=str(age))
    assert done.stderr.strip() == "found"
    assert (fake / "key-seen").read_text() == KEY
    assert KEY not in done.stdout + done.stderr
    calls = (fake / "sops-calls").read_text()
    assert str(project / "config/plane.enc.env") in calls and KEY not in calls


def test_a_file_without_the_key_is_skipped_for_the_next_candidate(tmp_path):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    (project / ".plane").mkdir()
    (project / "config/plane.enc.env").write_text("ENC")
    (project / ".plane/plane.enc.env").write_text("ENC")
    fake = fake_sops(tmp_path, "PLANE_API_KEY=")
    done = find_key(tmp_path, fake, project)
    assert done.stderr.strip() == "missing"
    assert (fake / "key-seen").read_text() == ""
    lists = (fake / "lists").read_text().splitlines()
    assert (
        str(project / "config/plane.enc.env") in lists
        and lists.count(str(project / ".plane/plane.enc.env")) == 2
    )


def test_no_sops_on_the_path_reports_the_key_missing(tmp_path):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    (project / "config/plane.enc.env").write_text("ENC")
    fake = tmp_path / "fake"
    fake.mkdir()
    script = sourced("key") + f'root="{project}"\nmain=""\nplane_find_key || echo missing'
    done = bash(script, tmp_path, PATH="/usr/bin:/bin", HOME=str(tmp_path / "home"))
    assert done.stdout.strip() == "missing"


# the launcher around its helpers


def installed(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    apply(project)
    return project


def launch(project, *args, cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    return subprocess.run(  # noqa: S603
        ["bash", str(project / ".plane/plane.sh"), *args],  # noqa: S607
        cwd=cwd or project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("name", HELPER_FILES)
def test_the_launcher_refuses_a_missing_helper_clearly(tmp_path, name):
    project = installed(tmp_path)
    (project / ".plane/lib" / name).unlink()
    for mode in ("session", "status", "mcp", "cli", "doctor", "bogus"):
        done = launch(project, mode)
        assert done.returncode == 1, (mode, done.stderr)
        assert done.stdout == ""
        assert f"lib/{name} is missing" in done.stderr


def test_the_launcher_finds_its_helpers_from_its_own_location_not_the_current_directory(tmp_path):
    project = installed(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "lib").mkdir(parents=True)
    for name in HELPER_FILES:
        (elsewhere / "lib" / name).write_text("exit 77\n")
    done = launch(project, "session", cwd=elsewhere)
    assert done.returncode == 0, done.stderr
    assert "Plane:" in json.loads(done.stdout)["systemMessage"]


# the installer


def test_apply_installs_and_records_every_helper_and_revert_removes_them(tmp_path):
    project = installed(tmp_path)
    receipt = json.loads((project / ".plane/install.json").read_text())
    for name, text in installer["HELPERS"].items():
        assert (project / ".plane/lib" / name).read_text() == text
        assert receipt["entries"][f".plane/lib/{name}"]["kind"] == f"helper/{name}"
    assert ".plane/lib" in receipt["directories"]
    revert(project)
    assert not (project / ".plane").exists()


def test_revert_keeps_a_foreign_file_in_the_helper_directory(tmp_path, capsys):
    project = installed(tmp_path)
    (project / ".plane/lib/mine.sh").write_text("echo mine\n")
    revert(project)
    assert (project / ".plane/lib/mine.sh").exists()
    assert "Kept ignored local files in .plane/: lib" in capsys.readouterr().out


def test_revert_refuses_a_modified_helper(tmp_path):
    project = installed(tmp_path)
    helper = project / ".plane/lib/key.sh"
    helper.write_text(helper.read_text() + "echo changed\n")
    with pytest.raises(ValueError, match="key.sh: changed since installation"):
        revert(project)


def test_a_reindented_helper_still_reverts(tmp_path):
    project = installed(tmp_path)
    helper = project / ".plane/lib/release.sh"
    helper.write_text(helper.read_text().replace("  ", "\t"))
    revert(project)
    assert not (project / ".plane").exists()


def test_the_helpers_are_line_safe_so_reindenting_cannot_hide_an_edit():
    for name, text in installer["HELPERS"].items():
        assert installer["shim_is_line_safe"](text), name
        assert installer["shim_digest"](text) in installer["HELPER_DIGESTS"][name]


def old_install(tmp_path, crlf=False):
    """A project as v0.23.0 left it: the single-file launcher and no helpers in the receipt."""
    project = installed(tmp_path)
    shutil.rmtree(project / ".plane/lib")
    receipt_path = project / ".plane/install.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["entries"] = {k: v for k, v in receipt["entries"].items() if "/lib/" not in k}
    receipt["directories"].remove(".plane/lib")
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")
    text = OLD_SHIM.read_text()
    (project / ".plane/plane.sh").write_bytes(
        (text.replace("\n", "\r\n") if crlf else text).encode()
    )
    return project


def test_the_fixture_is_the_v0_23_0_launcher():
    assert installer["shim_digest"](OLD_SHIM.read_text()) in installer["KNOWN_SHIM_SHA256"]
    assert len(OLD_SHIM.read_text().splitlines()) > 300


@pytest.mark.parametrize("crlf", [False, True])
def test_update_from_v0_23_0_replaces_the_launcher_and_adds_the_helpers(tmp_path, capsys, crlf):
    project = old_install(tmp_path, crlf)
    capsys.readouterr()
    update(project)
    out = capsys.readouterr().out
    assert (project / ".plane/plane.sh").read_text() == installer["SHIM"]
    for name, text in installer["HELPERS"].items():
        assert (project / ".plane/lib" / name).read_text() == text
        assert f"Added .plane/lib/{name}" in out
    assert "Updated .plane/plane.sh" in out
    receipt = json.loads((project / ".plane/install.json").read_text())
    assert ".plane/lib" in receipt["directories"]
    assert {k for k in receipt["entries"] if "/lib/" in k} == set(installer["HELPER_PATHS"])
    assert launch(project, "session").returncode == 0
    revert(project)
    assert not (project / ".plane").exists()


def test_an_old_install_is_reported_as_outdated_until_update_adds_the_helpers(tmp_path, capsys):
    project = old_install(tmp_path)
    capsys.readouterr()
    code = doctor(project, env={"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"]}, home=tmp_path)
    out = capsys.readouterr().out
    assert code == 1
    assert "launcher helper is not installed" in out
    assert "shim is not the current version" in out


def test_doctor_reports_a_missing_helper(tmp_path, capsys):
    project = installed(tmp_path)
    (project / ".plane/lib/toolchain.sh").unlink()
    capsys.readouterr()
    code = doctor(project, env={"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"]}, home=tmp_path)
    out = capsys.readouterr().out
    assert code == 1
    assert ".plane/lib/toolchain.sh: removed since installation" in out


def test_doctor_reports_a_modified_helper(tmp_path, capsys):
    project = installed(tmp_path)
    helper = project / ".plane/lib/key.sh"
    helper.write_text(helper.read_text() + "echo changed\n")
    capsys.readouterr()
    code = doctor(project, env={"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"]}, home=tmp_path)
    assert code == 1
    assert ".plane/lib/key.sh: changed since installation" in capsys.readouterr().out


def test_an_earlier_helper_version_is_reported_and_replaced_by_update(
    tmp_path, capsys, monkeypatch
):
    project = installed(tmp_path)
    helper = project / ".plane/lib/release.sh"
    old = installer["HELPERS"]["release.sh"] + "# an earlier release\n"
    helper.write_text(old)
    digest = installer["shim_digest"](old)
    refresh, current, _ = installer["REFRESHES"]["helper/release.sh"]
    monkeypatch.setitem(installer["REFRESHES"], "helper/release.sh", (refresh, current, {digest}))
    monkeypatch.setitem(
        installer["HELPER_DIGESTS"],
        "release.sh",
        {digest} | {installer["shim_digest"](installer["HELPERS"]["release.sh"])},
    )
    notes = installer["outdated"](
        project, json.loads((project / ".plane/install.json").read_text())
    )
    assert any("release.sh: launcher helper is not the current version" in n for n in notes)
    update(project)
    assert helper.read_text() == installer["HELPERS"]["release.sh"]


def test_an_edited_helper_is_left_alone_by_update_and_named(tmp_path, capsys):
    project = installed(tmp_path)
    helper = project / ".plane/lib/key.sh"
    helper.write_text(helper.read_text() + "echo mine\n")
    capsys.readouterr()
    update(project)
    assert helper.read_text().endswith("echo mine\n")
    assert ".plane/lib/key.sh: left unchanged" in capsys.readouterr().out


def test_update_restores_a_deleted_helper_and_revert_then_succeeds(tmp_path, capsys):
    project = installed(tmp_path)
    receipt = (project / ".plane/install.json").read_bytes()
    helper = project / ".plane/lib/key.sh"
    helper.unlink()
    capsys.readouterr()
    update(project)
    assert helper.read_text() == installer["HELPERS"]["key.sh"]
    assert "Restored .plane/lib/key.sh" in capsys.readouterr().out
    assert (project / ".plane/install.json").read_bytes() == receipt
    revert(project)
    assert not (project / ".plane").exists()


def test_update_restores_a_deleted_helper_directory(tmp_path):
    project = installed(tmp_path)
    for name in installer["HELPERS"]:
        (project / ".plane/lib" / name).unlink()
    (project / ".plane/lib").rmdir()
    update(project)
    for name, text in installer["HELPERS"].items():
        assert (project / ".plane/lib" / name).read_text() == text
