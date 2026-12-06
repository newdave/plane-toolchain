"""The pull request commit check in ci.yml, run for real against small git histories."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def check_script():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    steps = ci["jobs"]["check"]["steps"]
    return next(s for s in steps if s.get("name") == "Check commit messages")["run"]


def git(repo, *args):
    done = subprocess.run(  # noqa: S603 - fixed argv in a temporary repository
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def commit(repo, name, message):
    (repo / name).write_text(name)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "scripts").symlink_to(ROOT / "scripts")
    # An empty template keeps a developer's global git hooks out of the test repository.
    git(work, "init", "-q", "-b", "main", "--template=")
    commit(work, "base.txt", "chore: base")
    git(work, "switch", "-q", "-c", "feature")
    return work


def run_check(repo, *, title, base=None, head=None):
    env = {
        **os.environ,
        "BASE_SHA": base or git(repo, "rev-parse", "main"),
        "HEAD_SHA": head or git(repo, "rev-parse", "feature"),
        "PR_TITLE": title,
        "PR_BODY": "",
        "RUNNER_TEMP": str(repo.parent),
    }
    return subprocess.run(  # noqa: S603 - the workflow step, run in a temporary repository
        ["bash", "-e", "-c", check_script()],  # noqa: S607
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


def update_branch(repo):
    """What the "update branch" button does: advance main, then merge it into the feature."""
    git(repo, "switch", "-q", "main")
    commit(repo, "other.txt", "chore: other work on main")
    git(repo, "switch", "-q", "feature")
    git(repo, "merge", "-q", "--no-ff", "main", "-m", "Merge branch 'main' into feature")


def test_single_conventional_commit_passes(repo):
    commit(repo, "a.txt", "fix(cli): surface errors")
    assert run_check(repo, title="fix(cli): surface errors").returncode == 0


def test_update_branch_merge_commit_is_not_mistaken_for_the_only_commit(repo):
    # The release pull request is updated this way; the head is a merge commit.
    commit(repo, "a.txt", "chore(main): release 0.8.0")
    update_branch(repo)
    done = run_check(repo, title="chore(main): release 0.8.0")
    assert done.returncode == 0, done.stderr


def test_single_commit_without_a_conventional_title_fails(repo):
    commit(repo, "a.txt", "Surface Plane 403 errors")
    done = run_check(repo, title="fix(cli): surface errors")
    assert done.returncode == 1
    assert "Not a Conventional Commit title: 'Surface Plane 403 errors'" in done.stderr
    assert "squash commit" in done.stderr


def test_pull_request_title_must_be_conventional(repo):
    commit(repo, "a.txt", "fix(cli): surface errors")
    done = run_check(repo, title="Surface Plane 403 errors")
    assert done.returncode == 1
    assert "Not a Conventional Commit title: 'Surface Plane 403 errors'" in done.stderr


def test_several_commits_are_squashed_under_the_pull_request_title(repo):
    commit(repo, "a.txt", "wip")
    commit(repo, "b.txt", "more work")
    assert run_check(repo, title="feat: add the update command").returncode == 0
    assert run_check(repo, title="add the update command").returncode == 1


def test_ai_attribution_is_still_rejected(repo):
    commit(repo, "a.txt", "fix: x\n\nCo-authored-by: Claude <noreply@anthropic.com>")
    done = run_check(repo, title="fix: x")
    assert done.returncode == 1
    assert "AI attribution not allowed" in done.stderr
