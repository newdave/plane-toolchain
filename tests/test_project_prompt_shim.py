"""The installed shim's prompt subcommand emits the prompt hook for the consumer project."""

import os
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
apply = runpy.run_path(str(ROOT / "scripts/install_project.py"))["apply"]
# A space, a quote and the zsh extendedglob characters.
ODD = "pro ject's ^#~ dir"


def shim(project, *args, bash="bash", **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    env["PLANE_TOOLCHAIN"] = str(ROOT)
    env.update(extra)
    return subprocess.run(  # noqa: S603 - fixed local shim
        [bash, str(project / ".plane/plane.sh"), *args],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def zsh_run(script, **env):
    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh unavailable")
    base = {k: v for k, v in os.environ.items() if not k.startswith("PLANE_")}
    return subprocess.run(  # noqa: S603 - fixed local shell fixture
        [zsh, "-f", "-o", "extendedglob", "-c", script],
        env={**base, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def single_quoted(word):
    return "'" + word.replace("'", "'\\''") + "'"


@pytest.fixture
def project(tmp_path):
    path = tmp_path / ODD
    path.mkdir()
    apply(path)
    (path / "config/local.env").write_text("PLANE_ENABLED=false\n")
    return path


def test_prompt_prints_a_single_quoted_source_line(project):
    result = shim(project, "prompt")
    assert result.returncode == 0, result.stderr
    words = (f"{ROOT}/scripts/plane-prompt.zsh", str(project), str(ROOT))
    assert result.stdout == "source " + " ".join(single_quoted(w) for w in words) + "\n"
    assert "\\ " not in result.stdout


def test_prompt_fails_without_the_toolchain(project, tmp_path):
    result = shim(project, "prompt", PLANE_TOOLCHAIN=str(tmp_path / "absent"))
    assert result.returncode == 1
    assert result.stdout == ""
    assert "plane-toolchain not found" in result.stderr


def test_prompt_hook_shows_project_state_in_zsh_with_extendedglob(project):
    hook = shim(project, "prompt").stdout
    result = zsh_run(
        f"""
PS1='original> '
{hook}
_plane_toolchain_prompt
[[ $_plane_toolchain_root == "$PROJECT" ]] || exit 2
[[ $PS1 == '[Plane:disabled] original> ' ]] || {{ print -r -- "PS1: $PS1"; exit 1; }}
_plane_toolchain_prompt_remove
[[ $PS1 == 'original> ' ]] || exit 3
""",
        PROJECT=str(project),
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_prompt_cache_key_follows_the_project_config_files(project):
    hook = shim(project, "prompt").stdout
    result = zsh_run(
        f"""
PS1='original> '
{hook}
_plane_toolchain_prompt
first=$PS1
[[ $first == '[Plane:disabled] original> ' ]] || exit 1
# Inside the 30 second window: only a changed project file can refresh the state.
print 'PLANE_ENABLED=true' > "$PROJECT/config/local.env"
_plane_toolchain_prompt
[[ $PS1 != "$first" ]] || {{ print -r -- "stale: $PS1"; exit 2; }}
[[ $_plane_toolchain_stamp == *'|config/plane.enc.env:absent:'* ]] || exit 3
""",
        PROJECT=str(project),
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


@pytest.fixture(params=["/bin/bash", "path"])
def bash(request):
    if request.param == "/bin/bash":
        if not os.path.exists("/bin/bash"):
            pytest.skip("/bin/bash absent")
        return "/bin/bash"
    return shutil.which("bash") or pytest.skip("bash unavailable")


def test_prompt_paths_read_literally_in_zsh(tmp_path, bash):
    # Space, quote, extendedglob characters and a newline, under each bash.
    path = tmp_path / "a b'c ^#~ d\ne"
    path.mkdir()
    apply(path)
    hook = shim(path, "prompt", bash=bash).stdout
    result = zsh_run(
        f"""
source() {{ [[ $2 == "$WANT" && $3 == "$TC" ]] || exit 1; }}
{hook}
""",
        WANT=str(path),
        TC=str(ROOT),
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_prompt_does_not_run_code_from_a_quote_in_the_path(tmp_path, bash):
    path = tmp_path / "x'; touch SENTINEL; '"
    path.mkdir()
    apply(path)
    hook = shim(path, "prompt", bash=bash).stdout
    result = zsh_run(
        f"""
cd "$WORK"
source() {{ [[ $2 == "$WANT" ]] || exit 1; }}
{hook}
""",
        WORK=str(tmp_path),
        WANT=str(path),
    )
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)
    assert not (tmp_path / "SENTINEL").exists()
    assert not (path / "SENTINEL").exists()
