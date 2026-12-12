"""`.plane/plane.sh mcp` and `cli` find PLANE_API_KEY in the environment or through sops (PTC-199)."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
OTHER = "plane_api_SOPSVALUE456"

pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="bash unavailable")

FAKES = {
    # `sops decrypt --input-type dotenv --output-type dotenv FILE`: needs an age key, and decrypts
    # a file whose text is "ENC:<dotenv>" to that dotenv. Records each file it is asked about.
    "sops": """#!/bin/sh
[ "$1" = decrypt ] || exit 2
[ "$2 $3 $4 $5" = "--input-type dotenv --output-type dotenv" ] || exit 2
file="$6"
echo "$file" >>"$FAKE_DIR/sops-calls"
echo "$SOPS_AGE_KEY_FILE" >"$FAKE_DIR/age-used"
[ -n "$SOPS_AGE_KEY" ] || [ -f "$SOPS_AGE_KEY_FILE" ] || exit 1
head -c 4 "$file" | grep -q '^ENC:' || exit 1
tail -c +5 "$file"
""",
    # Records what the child holds instead of starting the toolchain.
    "uv": """#!/bin/sh
printf %s "$PLANE_API_KEY" >"$FAKE_DIR/child-key"
printf '%s\\n' "$*" >"$FAKE_DIR/child-argv"
pwd -P >"$FAKE_DIR/child-cwd"
printf %s "$PLANE_CONFIG_ROOT" >"$FAKE_DIR/child-root"
printf %s "${PLANE_PROJECT-unset}" >"$FAKE_DIR/child-project"
env | grep '^SOPS_' >"$FAKE_DIR/child-sops" || true
""",
}


def make_fakes(tmp_path):
    fake = tmp_path / "fake"
    fake.mkdir()
    for name, body in FAKES.items():
        (fake / name).write_text(body)
        (fake / name).chmod(fake.stat().st_mode | stat.S_IXUSR)
    return fake


@pytest.fixture
def project(tmp_path):
    target = tmp_path / "project"
    target.mkdir()
    installer["apply"](target)
    return target, make_fakes(tmp_path)


def run(project, *args, **extra):
    target, fake = project
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "SOPS_", "XDG_"))}
    env.update(
        PATH=f"{fake}:{os.environ['PATH']}",
        FAKE_DIR=str(fake),
        HOME=str(fake / "home"),
        PLANE_TOOLCHAIN=str(ROOT),
        PLANE_ENABLED="true",
    )
    env.update(extra)
    (fake / "child-key").unlink(missing_ok=True)
    (fake / "sops-calls").unlink(missing_ok=True)
    result = subprocess.run(  # noqa: S603
        ["bash", str(target / ".plane/plane.sh"), *args],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    child = fake / "child-key"
    return result, child.read_text() if child.exists() else None


def calls(fake):
    path = fake / "sops-calls"
    return path.read_text().split() if path.exists() else []


def enc(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("ENC:" + text)


def age(fake, where="home/.config/sops/age/keys.txt"):
    (fake / where).parent.mkdir(parents=True, exist_ok=True)
    (fake / where).write_text("AGE-SECRET-KEY-X\n")
    return fake / where


def test_environment_key_wins_and_sops_is_never_called(project):
    target, fake = project
    enc(target / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    age(fake)
    result, child = run(project, "cli", "task", "list", PLANE_API_KEY="from-env_1")
    assert child == "from-env_1"
    assert calls(fake) == []
    assert "task list" in (fake / "child-argv").read_text()
    assert "from-env_1" not in result.stdout + result.stderr + (fake / "child-argv").read_text()


def test_candidates_are_tried_in_order_and_files_without_the_key_are_skipped(project):
    target, fake = project
    age(fake)
    enc(target / "config/plane.enc.env", "OTHER=1\n")
    enc(target / ".plane/plane.enc.env", "PLANE_API_KEY=\n")
    user = fake / "home/.config/plane-toolchain/plane.enc.env"
    enc(user, f"PLANE_API_KEY={OTHER}\n")
    result, child = run(project, "cli", "task", "list")
    assert child == OTHER
    assert calls(fake) == [
        str(target / "config/plane.enc.env"),
        str(target / ".plane/plane.enc.env"),
        str(user),
    ]
    assert OTHER not in result.stdout + result.stderr + (fake / "child-argv").read_text()


def test_the_first_file_holding_the_key_wins(project):
    target, fake = project
    age(fake)
    enc(target / ".plane/plane.enc.env", "PLANE_API_KEY=second\n")
    enc(target / "config/plane.enc.env", "PLANE_API_KEY=first\n")
    assert run(project, "mcp")[1] == "first"
    assert "plane_toolchain.facade" in (fake / "child-argv").read_text()


def test_a_linked_worktree_falls_back_to_the_main_checkout(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", str(main)], check=True)  # noqa: S603, S607
    subprocess.run(  # noqa: S603
        ["git", "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"],  # noqa: S607
        check=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@e",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@e",
        },
    )
    linked = tmp_path / "linked"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(linked)], check=True)  # noqa: S603, S607
    installer["apply"](linked)
    fake = tmp_path / "fake"
    fake.mkdir()
    for name, body in FAKES.items():
        (fake / name).write_text(body)
        (fake / name).chmod(fake.stat().st_mode | stat.S_IXUSR)
    age(fake)
    enc(main / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    result, child = run((linked, fake), "cli")
    assert child == OTHER
    assert calls(fake)[-1] == str(main / "config/plane.enc.env")


def test_age_key_search_order(project):
    target, fake = project
    enc(target / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    assert run(project, "cli")[1] is None
    mac = age(fake, "home/Library/Application Support/sops/age/keys.txt")
    assert run(project, "cli")[1] == OTHER
    assert (fake / "age-used").read_text().strip() == str(mac)
    xdg = age(fake, "xdg/sops/age/keys.txt")
    result, child = run(project, "cli", XDG_CONFIG_HOME=str(fake / "xdg"))
    assert child == OTHER
    assert (fake / "age-used").read_text().strip() == str(xdg)
    explicit = age(fake, "explicit.txt")
    run(project, "cli", SOPS_AGE_KEY_FILE=str(explicit))
    assert (fake / "age-used").read_text().strip() == str(explicit)
    assert run(project, "cli", SOPS_AGE_KEY="AGE-SECRET-KEY-Y")[1] == OTHER


@pytest.mark.parametrize("command", ["cli", "mcp"])
def test_age_key_variables_never_reach_the_toolchain(project, command):
    target, fake = project
    enc(target / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    default = age(fake)
    explicit = age(fake, "explicit.txt")
    for extra in ({}, {"SOPS_AGE_KEY_FILE": str(explicit)}, {"SOPS_AGE_KEY": "AGE-SECRET-KEY-Y"}):
        result, child = run(project, command, **extra)
        assert child == OTHER, result.stderr
        assert (fake / "child-sops").read_text() == ""
    run(project, command)
    assert (fake / "age-used").read_text().strip() == str(default)


def test_missing_age_key_or_sops_fails_naming_the_key_and_paths_only(project):
    target, fake = project
    enc(target / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    result, child = run(project, "cli")
    assert (result.returncode, child) == (1, None)
    assert "PLANE_API_KEY" in result.stderr
    assert str(target / "config/plane.enc.env") in result.stderr
    age(fake)
    (fake / "sops").unlink()
    result, child = run(project, "mcp", PATH=f"{Path(sys.executable).parent}:/usr/bin:/bin")
    assert (result.returncode, child) == (1, None)
    assert "PLANE_API_KEY" in result.stderr
    for out in (result.stdout, result.stderr):
        assert OTHER not in out
    assert result.stdout == ""


def test_the_key_never_appears_in_output_or_argument_vectors(project):
    target, fake = project
    age(fake)
    enc(target / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    result, child = run(project, "cli", "task", "list")
    assert child == OTHER
    assert OTHER not in result.stdout + result.stderr
    assert OTHER not in (fake / "child-argv").read_text()
    assert OTHER not in "".join(calls(fake))


def test_disabled_plane_starts_without_a_key(project):
    _, fake = project
    result, child = run(project, "mcp", PLANE_ENABLED="false")
    assert result.returncode == 0
    assert child == ""
    assert calls(fake) == []
    assert "plane_toolchain.facade" in (fake / "child-argv").read_text()


TEST_KEY = {"PLANE_API_KEY": "from-env_1"}
FILE_PROJECT = "00000000-0000-4000-8000-000000000001"
EXPORTED_PROJECT = "00000000-0000-4000-8000-000000000002"


@pytest.mark.parametrize(
    ("exported", "expected"),
    [(None, FILE_PROJECT), ("", FILE_PROJECT), (EXPORTED_PROJECT, EXPORTED_PROJECT)],
)
def test_mcp_exports_the_project_from_local_env_unless_already_exported(
    project, exported, expected
):
    target, fake = project
    local = target / "config/local.env"
    local.write_text(local.read_text() + f"PLANE_PROJECT={FILE_PROJECT}\n")
    extra = dict(TEST_KEY)
    if exported is not None:
        extra["PLANE_PROJECT"] = exported
    result, _ = run(project, "mcp", **extra)
    assert result.returncode == 0, result.stderr
    assert (fake / "child-project").read_text() == expected


def test_mcp_without_a_project_leaves_it_unset_for_the_facade_to_refuse(project):
    _, fake = project
    result, _ = run(project, "mcp", **TEST_KEY)
    assert result.returncode == 0, result.stderr
    assert (fake / "child-project").read_text() == "unset"


def test_the_shim_has_no_secret_store_or_key_subcommand():
    text = (ROOT / "templates/project/plane.sh").read_text()
    for word in ("security ", "secret-tool", "pbpaste", "xclip", "keychain", "key set"):
        assert word not in text


def toolchain_checkout(where):
    """A tree shaped like a toolchain checkout, holding the current launcher template."""
    launcher = where / "templates/project/plane.sh"
    launcher.parent.mkdir(parents=True)
    launcher.write_text((ROOT / "templates/project/plane.sh").read_text())
    shutil.copytree(ROOT / "templates/project/lib", launcher.parent / "lib")
    session = where / "src/plane_toolchain/session.py"
    session.parent.mkdir(parents=True)
    session.write_text("print('enabled')\n")
    return launcher


def launch(fake, script, *args, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PLANE_", "SOPS_", "XDG_"))}
    env.update(PATH=f"{fake}:{os.environ['PATH']}", FAKE_DIR=str(fake), HOME=str(fake / "home"))
    env.update(extra)
    return subprocess.run(  # noqa: S603
        ["bash", str(script), *args],  # noqa: S607
        env=env,
        cwd=fake,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_template_run_in_place_treats_its_toolchain_checkout_as_the_project(tmp_path):
    # This repository registers `templates/project/plane.sh mcp` for itself; it is not installed.
    checkout = tmp_path / "toolchain"
    launcher = toolchain_checkout(checkout)
    fake = make_fakes(tmp_path)
    age(fake)
    enc(checkout / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    result = launch(fake, launcher, "mcp")
    assert result.returncode == 0, result.stderr
    assert (fake / "child-key").read_text() == OTHER
    assert calls(fake) == [str(checkout / "config/plane.enc.env")]
    assert Path((fake / "child-cwd").read_text().strip()) == checkout.resolve()
    assert Path((fake / "child-root").read_text()) == checkout.resolve()
    assert "plane_toolchain.facade" in (fake / "child-argv").read_text()
    assert OTHER not in result.stdout + result.stderr


def test_an_installed_project_inside_a_toolchain_checkout_keeps_its_own_root(tmp_path):
    checkout = tmp_path / "toolchain"
    toolchain_checkout(checkout)
    target = checkout / "project"
    target.mkdir()
    installer["apply"](target)
    fake = make_fakes(tmp_path)
    age(fake)
    enc(target / "config/plane.enc.env", f"PLANE_API_KEY={OTHER}\n")
    result = launch(
        fake, target / ".plane/plane.sh", "mcp", PLANE_TOOLCHAIN=str(ROOT), PLANE_ENABLED="true"
    )
    assert result.returncode == 0, result.stderr
    assert (fake / "child-key").read_text() == OTHER
    assert Path((fake / "child-root").read_text()) == target.resolve()
    assert Path((fake / "child-cwd").read_text().strip()) == ROOT.resolve()
