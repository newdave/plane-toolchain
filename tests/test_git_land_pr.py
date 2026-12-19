"""Run scripts/git-land-pr.sh against a local origin with a fake gh, so nothing reaches GitHub."""

# The subprocesses run git and the script under test with fixed local arguments.
# ruff: noqa: S603, S607
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/git-land-pr.sh"

FAKE_GH = """#!/usr/bin/env bash
# A stand-in for gh that records its arguments and answers from the local bare origin.
printf '%s\\n' "$*" >> "$GH_LOG"
case "$1 $2" in
    "pr list") exit 0 ;;
    "pr create") echo "https://github.com/example/repo/pull/7" ;;
    "pr view")
        case "$*" in
            *headRefOid*) git --git-dir="$ORIGIN" rev-parse "refs/heads/$BRANCH" ;;
            *state*) echo MERGED ;;
        esac ;;
    "run list") echo 123 ;;
    "run watch") exit "${CI_EXIT:-0}" ;;
    "run view")
        # RUN_STATES holds one answer per line; the last one repeats.
        n=$(grep -c '^run view' "$GH_LOG")
        state=$(printf '%s\\n' "${RUN_STATES:-completed failure}" | sed -n "${n}p")
        [ -n "$state" ] || state=$(printf '%s\\n' "${RUN_STATES:-completed failure}" | tail -n 1)
        [ "$state" != error ] || exit 1
        echo "$state" ;;
    "pr merge")
        [ -z "${FAIL_MERGE:-}" ] || exit 1
        # With MOVE_MAIN set, the first merge finds main moved on, as when another PR lands.
        if [ -n "${MOVE_MAIN:-}" ] && [ ! -e "$GH_LOG.moved" ]; then
            touch "$GH_LOG.moved"
            git --git-dir="$ORIGIN" update-ref refs/heads/main "$MOVE_MAIN"
            exit 1
        fi
        # Work that arrives after the checked commit was merged.
        [ -z "${LATE_LOCAL:-}" ] || git -C "$LATE_LOCAL" commit -q --allow-empty -m late
        [ -z "${LATE_EDIT:-}" ] || echo late > "$LATE_EDIT"
        [ -z "${LATE_REMOTE:-}" ] ||
            git --git-dir="$ORIGIN" update-ref "refs/heads/$BRANCH" "$LATE_REMOTE"
        exit 0 ;;
    *) echo "unexpected gh call: $*" >&2; exit 99 ;;
esac
"""


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(cwd, name, text):
    (Path(cwd) / name).write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", f"add {name}")


@pytest.fixture
def repo(tmp_path):
    origin = tmp_path / "origin.git"
    main = tmp_path / "main"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(main))
    for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid")):
        git(main, "config", key, value)
    commit(main, "README", "base\n")
    git(main, "push", "-q", "origin", "main")
    worktree = tmp_path / "wt"
    git(main, "worktree", "add", "-q", "-b", "worktree-feature", str(worktree))
    commit(worktree, "feature", "change\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GH_LOG": str(tmp_path / "gh.log"),
        "ORIGIN": str(origin),
        "BRANCH": "worktree-feature",
        "GIT_LAND_PR_POLL": "0",
        "GIT_LAND_PR_TIMEOUT": "5",
    }
    return {"origin": origin, "main": main, "worktree": worktree, "env": env, "tmp": tmp_path}


def land(repo, *args, cwd=None, **env):
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=cwd or repo["worktree"],
        env={**repo["env"], **env},
        capture_output=True,
        text=True,
        check=False,
    )


def gh_calls(repo):
    log = repo["tmp"] / "gh.log"
    return log.read_text().splitlines() if log.exists() else []


def test_lands_the_branch_and_cleans_up(repo):
    sha = git(repo["worktree"], "rev-parse", "HEAD")
    result = land(repo)
    assert result.returncode == 0, result.stderr
    assert f"pr merge 7 --squash --match-head-commit {sha}" in gh_calls(repo)
    assert not repo["worktree"].exists()
    assert git(repo["main"], "branch", "--list", "worktree-feature") == ""
    assert git(repo["main"], "ls-remote", "--heads", "origin", "worktree-feature") == ""


def test_a_failed_ci_run_keeps_the_branch_and_does_not_merge(repo):
    result = land(repo, CI_EXIT="1")
    assert result.returncode != 0
    assert "run 123 failed" in result.stderr
    assert not any(call.startswith("pr merge") for call in gh_calls(repo))
    assert repo["worktree"].exists()


@pytest.mark.parametrize(
    ("states", "watches"),
    [("completed success", 1), ("in_progress \nerror\ncompleted success", 3)],
)
def test_a_watch_that_stops_early_does_not_count_as_a_failed_run(repo, states, watches):
    result = land(repo, CI_EXIT="1", RUN_STATES=states)
    assert result.returncode == 0, result.stderr
    calls = gh_calls(repo)
    assert sum(call.startswith("run watch") for call in calls) == watches
    assert any(call.startswith("pr merge") for call in calls)


def test_a_run_that_never_finishes_stops_at_the_time_limit(repo):
    result = land(repo, CI_EXIT="1", RUN_STATES="in_progress ", GIT_LAND_PR_TIMEOUT="1")
    assert result.returncode != 0
    assert "no result of ci.yml run 123 after 1s" in result.stderr
    assert not any(call.startswith("pr merge") for call in gh_calls(repo))
    assert repo["worktree"].exists()


def test_a_branch_behind_main_is_brought_up_to_date_by_a_merge(repo):
    commit(repo["main"], "other", "main moved\n")
    git(repo["main"], "push", "-q", "origin", "main")
    result = land(repo)
    assert result.returncode == 0, result.stderr
    merge_line = next(c for c in gh_calls(repo) if c.startswith("pr merge"))
    landed = merge_line.rsplit(" ", 1)[1]
    parents = git(repo["origin"], "log", "-1", "--format=%P", landed).split()
    assert len(parents) == 2


def test_refuses_uncommitted_changes_in_the_branch_worktree(repo):
    (repo["worktree"] / "feature").write_text("edited\n")
    result = land(repo)
    assert result.returncode != 0
    assert "uncommitted changes" in result.stderr
    assert gh_calls(repo) == []


def test_refuses_to_land_main(repo):
    result = land(repo, "main", cwd=repo["main"])
    assert result.returncode == 64
    assert "not main" in result.stderr


def test_rejects_an_unknown_flag(repo):
    result = land(repo, "--bogus")
    assert result.returncode == 64
    assert "unknown flag --bogus" in result.stderr


def test_main_moving_during_ci_is_merged_in_and_retried(repo):
    git(repo["main"], "switch", "-q", "-c", "later")
    commit(repo["main"], "later", "landed meanwhile\n")
    git(repo["main"], "push", "-q", "origin", "later")
    later = git(repo["main"], "rev-parse", "HEAD")
    git(repo["main"], "switch", "-q", "main")
    result = land(repo, MOVE_MAIN=later)
    assert result.returncode == 0, result.stderr
    merges = [c for c in gh_calls(repo) if c.startswith("pr merge")]
    assert len(merges) == 2
    retried = merges[1].rsplit(" ", 1)[1]
    assert later in git(repo["origin"], "log", "-1", "--format=%P", retried).split()
    assert "attempt 2 of 3" in result.stderr


def test_a_refused_merge_with_main_unchanged_stops(repo):
    result = land(repo, FAIL_MERGE="1")
    assert result.returncode != 0
    assert "refused to merge" in result.stderr
    assert repo["worktree"].exists()


def remote_head(repo):
    line = git(repo["main"], "ls-remote", "--heads", "origin", "worktree-feature")
    return line.split()[0] if line else ""


def test_a_local_commit_after_the_merge_keeps_the_branches_and_worktree(repo):
    merged = git(repo["worktree"], "rev-parse", "HEAD")
    result = land(repo, LATE_LOCAL=str(repo["worktree"]))
    assert result.returncode == 0, result.stderr
    late = git(repo["worktree"], "rev-parse", "HEAD")
    assert late != merged
    assert git(repo["main"], "rev-parse", "worktree-feature") == late
    assert remote_head(repo) == merged
    assert f"the local branch worktree-feature has moved to {late}" in result.stderr


def test_a_remote_commit_after_the_merge_keeps_the_branches_and_worktree(repo):
    merged = git(repo["worktree"], "rev-parse", "HEAD")
    git(repo["main"], "switch", "-q", "-c", "later", "worktree-feature")
    commit(repo["main"], "later", "pushed by someone else\n")
    git(repo["main"], "push", "-q", "origin", "later")
    late = git(repo["main"], "rev-parse", "HEAD")
    git(repo["main"], "switch", "-q", "main")
    result = land(repo, LATE_REMOTE=late)
    assert result.returncode == 0, result.stderr
    assert remote_head(repo) == late
    assert git(repo["worktree"], "rev-parse", "HEAD") == merged
    assert f"origin/worktree-feature has moved to {late}" in result.stderr


def test_an_edit_after_the_merge_keeps_the_worktree_and_its_branch(repo):
    result = land(repo, LATE_EDIT=str(repo["worktree"] / "feature"))
    assert result.returncode == 0, result.stderr
    assert (repo["worktree"] / "feature").read_text() == "late\n"
    assert git(repo["main"], "branch", "--list", "worktree-feature") != ""
    assert "could not remove" in result.stderr


def test_a_branch_that_github_deletes_first_is_not_reported_as_kept(repo):
    real = shutil.which("git")
    wrapper = repo["tmp"] / "bin/git"
    wrapper.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in *--force-with-lease*)\n'
        f'    "{real}" --git-dir="$ORIGIN" update-ref -d "refs/heads/$BRANCH" ;;\n'
        "esac\n"
        f'exec "{real}" "$@"\n'
    )
    wrapper.chmod(0o755)
    result = land(repo)
    assert result.returncode == 0, result.stderr
    assert "it is kept" not in result.stdout + result.stderr
    assert remote_head(repo) == ""
