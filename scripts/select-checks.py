#!/usr/bin/env python3
"""Choose which CI checks the changed paths need.

Prints `key=value` lines for `$GITHUB_OUTPUT`:

    lint=true            ruff lint and format check (always selected)
    lint_ci=true|false   actionlint, zizmor and shellcheck
    pytest=none|partial|full
    tests=<files>        space-separated test files when pytest=partial

The reasons go to stderr. Any doubt selects everything: an unknown path, a manual run, an
all-zero or missing base commit, or a diff that cannot be computed. Every push runs everything. Only the full run enforces
the coverage floor, so a partial run never replaces it for changes to the code under test.
"""

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZERO_SHA = "0" * 40

# Documentation that no test reads. A path that also matches a rule below is not treated as
# documentation.
DOC_PATTERNS = [
    "docs/**",
    "LICENSE",
    ".github/ISSUE_TEMPLATE/**",
    ".github/*.md",
]

# Each rule: (pattern, run lint:ci, test files). The first matching rule wins, so the specific
# rules come before the general ones. A path that matches no rule selects the full suite.
RULES = [
    # Tests read these documents.
    ("docs/github-actions.md", False, ["tests/test_github_actions.py"]),
    ("docs/decisions/0002-*.md", False, ["tests/test_github_actions.py"]),
    ("docs/agent-workflow.md", False, ["tests/test_project_skill.py"]),
    # Workflow files, rulesets and linter configuration.
    (
        ".github/workflows/release.yml",
        True,
        [
            "tests/test_ci_config.py",
            "tests/test_release_config.py",
            "tests/test_release_archives.py",
        ],
    ),
    (
        ".github/workflows/*",
        True,
        [
            "tests/test_ci_config.py",
            "tests/test_release_config.py",
            "tests/test_github_evidence.py",
        ],
    ),
    (".github/rulesets/*", True, ["tests/test_ci_config.py", "tests/test_release_config.py"]),
    (".github/zizmor.yml", True, ["tests/test_ci_config.py", "tests/test_release_config.py"]),
    (".github/actionlint.yaml", True, ["tests/test_ci_config.py", "tests/test_release_config.py"]),
    (".github/CODEOWNERS", True, ["tests/test_ci_config.py", "tests/test_release_config.py"]),
    (
        ".github/actions/*",
        True,
        [
            "tests/test_ci_config.py",
            "tests/test_github_actions.py",
            "tests/test_github_evidence.py",
        ],
    ),
    # The GitHub examples and the scripts that install them.
    (
        "examples/github/*",
        True,
        [
            "tests/test_github_examples.py",
            "tests/test_workflow_install.py",
            "tests/test_github_actions.py",
        ],
    ),
    (
        "scripts/github_examples.py",
        False,
        ["tests/test_github_examples.py", "tests/test_workflow_install.py"],
    ),
    ("scripts/github_plane_config.py", False, ["tests/test_github_plane_config.py"]),
    # The project installer is the package scripts/plane_install behind the entry script
    # scripts/install_project.py. A module that other modules build on selects every installer
    # test; a module for one command selects the tests of that command and of what calls it.
    (
        "scripts/plane_install/key.py",
        False,
        [
            "tests/test_project_key.py",
            "tests/test_project_key_prompt.py",
            "tests/test_project_install.py",
        ],
    ),
    (
        "scripts/plane_install/skills.py",
        False,
        [
            "tests/test_project_skill.py",
            "tests/test_project_selfhosted.py",
            "tests/test_project_update_resume.py",
        ],
    ),
    (
        "scripts/plane_install/update.py",
        False,
        [
            "tests/test_project_update.py",
            "tests/test_project_update_resume.py",
            "tests/test_project_toolchain_path.py",
            "tests/test_project_doctor.py",
            "tests/test_project_deploy.py",
        ],
    ),
    (
        "scripts/plane_install/doctor.py",
        False,
        [
            "tests/test_project_doctor.py",
            "tests/test_project_toolchain_outside.py",
            "tests/test_project_toolchain_path.py",
            "tests/test_project_deploy.py",
        ],
    ),
    (
        "scripts/plane_install/label.py",
        False,
        ["tests/test_project_install.py", "tests/test_project_selfhosted.py"],
    ),
    (
        "scripts/plane_install/localenv.py",
        False,
        [
            "tests/test_project_env_parser.py",
            "tests/test_project_toolchain_path.py",
            "tests/test_project_install.py",
            "tests/test_project_deploy.py",
        ],
    ),
    # The list of release files is read by the archive builder and by the installer's deployment.
    (
        "scripts/release-files.txt",
        False,
        ["tests/test_project_deploy.py", "tests/test_release_archives.py"],
    ),
    (
        "scripts/plane_install/*",
        False,
        ["tests/test_project_*.py", "tests/test_release_archives.py"],
    ),
    # The entry script and the helper that loads the package for tests.
    (
        "scripts/install_project.py",
        False,
        ["tests/test_project_*.py", "tests/test_release_archives.py"],
    ),
    ("tests/support_installer.py", False, ["tests/test_project_*.py"]),
    # The facade tests run templates/project/plane.sh as their launcher.
    (
        "templates/*",
        True,
        [
            "tests/test_project_*.py",
            "tests/test_release_archives.py",
            "tests/test_facade.py",
            "tests/test_session.py",
        ],
    ),
    ("apply.sh", True, ["tests/test_project_*.py"]),
    ("update.sh", True, ["tests/test_project_*.py"]),
    ("scripts/build-release-archives.sh", True, ["tests/test_release_archives.py"]),
    # Smaller scripts with their own tests.
    (
        "scripts/check-commit-msg.py",
        False,
        ["tests/test_check_commit_msg.py", "tests/test_ci_config.py"],
    ),
    (
        "scripts/plane-prompt.zsh",
        False,
        [
            "tests/test_project_prompt_shim.py",
            "tests/test_review_gaps_prompt_cache.py",
            "tests/test_session.py",
        ],
    ),
]


def is_doc(path):
    if path.endswith(".md"):
        # A Markdown file counts as documentation at the top level, in docs/ or directly in
        # .github/. Markdown elsewhere (templates, fixtures) can be test input.
        return "/" not in path or path.startswith("docs/") or fnmatch.fnmatch(path, ".github/*.md")
    return any(fnmatch.fnmatch(path, p) for p in DOC_PATTERNS)


def expand(patterns):
    out = []
    for pattern in patterns:
        out.extend(sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob(pattern)))
    return out


def is_test_file(path):
    return path.startswith("tests/test_") and path.endswith(".py") and path.count("/") == 1


def select(paths):
    """Return (lint_ci, pytest mode, test files, reasons) for the changed paths."""
    paths = sorted({p for p in paths if p})
    lint_ci = False
    tests = set()
    reasons = []
    full = False
    for path in paths:
        if is_doc(path) and not any(fnmatch.fnmatch(path, r[0]) for r in RULES):
            reasons.append(f"{path}: documentation, lint only")
            continue
        if is_test_file(path):
            if (ROOT / path).is_file():
                tests.add(path)
                reasons.append(f"{path}: changed test file, run it")
            else:
                full = True
                reasons.append(f"{path}: test file removed, run everything")
            continue
        for pattern, wants_lint_ci, files in RULES:
            if fnmatch.fnmatch(path, pattern):
                tests.update(expand(files))
                lint_ci = lint_ci or wants_lint_ci
                reasons.append(f"{path}: matches {pattern}")
                break
        else:
            full = True
            reasons.append(f"{path}: no rule for this path, run everything")
    if full:
        return True, "full", [], reasons
    # A rule may select a test file that was deleted or renamed: fall back rather than skip.
    if any(not (ROOT / t).is_file() for t in tests):
        return True, "full", [], [*reasons, "a selected test file is missing, run everything"]
    return lint_ci, ("partial" if tests else "none"), sorted(tests), reasons


def changed_paths(event, base, head):
    """Return the changed paths, or None when they cannot be determined."""
    if event not in ("pull_request", "push") or not base or set(base) == {"0"}:
        return None
    spec = f"{base}...{head}" if event == "pull_request" else f"{base}..{head}"
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, revisions follow `--`
            ["git", "diff", "--name-only", "--no-renames", spec, "--"],  # noqa: S607
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, OSError):
        return None
    return result.stdout.splitlines()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event", required=True, help="GitHub event name")
    parser.add_argument("--base", default="", help="PR base SHA, or the push's before SHA")
    parser.add_argument("--head", default="HEAD", help="Head revision (default HEAD)")
    args = parser.parse_args(argv)

    paths = changed_paths(args.event, args.base, args.head)
    if args.event == "push":
        # A pull request may have passed with a partial run, so the merge to main is the
        # backstop that runs everything and enforces the coverage floor.
        lint_ci, mode, tests = True, "full", []
        print("push: run everything", file=sys.stderr)
    elif paths is None:
        lint_ci, mode, tests = True, "full", []
        print(f"event {args.event}: changes unknown, run everything", file=sys.stderr)
    elif not paths:
        # An empty diff (for example a merge that changes nothing) has nothing to test.
        lint_ci, mode, tests = False, "none", []
        print("no changed paths, lint only", file=sys.stderr)
    else:
        lint_ci, mode, tests, reasons = select(paths)
        for reason in reasons:
            print(reason, file=sys.stderr)
    print("lint=true")
    print(f"lint_ci={str(lint_ci).lower()}")
    print(f"pytest={mode}")
    print(f"tests={' '.join(tests)}")


if __name__ == "__main__":
    main()
