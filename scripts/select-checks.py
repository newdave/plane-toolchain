#!/usr/bin/env python3
"""Choose which CI checks the changed paths need.

With `--validate` it instead checks the outputs that an earlier run wrote, taken from the
environment, and exits non-zero unless they are complete.

With `--local` it selects the tests for `mise run check` on a developer's machine. The changed
paths are everything that differs from the merge base with `origin/main` (or `--base`): commits,
staged and unstaged edits, and untracked files. Locally, a changed module under
`src/plane_toolchain/` selects the tests that reach it or any package module importing it,
through imports, test helpers, or scripts and templates that run it, instead of the whole suite.
CI never uses that mapping.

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
import ast
import fnmatch
import os
import re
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
    ("CHANGELOG.md", False, ["tests/test_version.py"]),
    ("docs/github-actions.md", False, ["tests/test_github_actions.py"]),
    ("docs/decisions/0002-*.md", False, ["tests/test_github_actions.py"]),
    ("docs/agent-workflow.md", False, ["tests/test_project_skill.py"]),
    ("docs/reference.md", False, ["tests/test_docs_facts.py"]),
    ("docs/technology-stack.md", False, ["tests/test_docs_facts.py"]),
    ("docs/tool-coverage.md", False, ["tests/test_docs_facts.py"]),
    # Workflow files, rulesets and linter configuration.
    (
        ".github/workflows/release.yml",
        True,
        [
            "tests/test_ci_config.py",
            "tests/test_release_config.py",
            "tests/test_release_archives.py",
            "tests/test_release_tag.py",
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
    # The shipped skills, which the installer reads and the archives carry.
    (
        "skills/*",
        False,
        ["tests/test_project_*.py", "tests/test_skill_*.py", "tests/test_release_archives.py"],
    ),
    ("apply.sh", True, ["tests/test_project_*.py"]),
    ("update.sh", True, ["tests/test_project_*.py"]),
    ("scripts/build-release-archives.sh", True, ["tests/test_release_archives.py"]),
    ("scripts/release-tag-commit.sh", True, ["tests/test_release_tag.py"]),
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


# The tests that build the release archives and deploy the same files.
ARCHIVE_TESTS = ["tests/test_release_archives.py", "tests/test_project_deploy.py"]


def packaged_patterns():
    """The paths and globs that the release archives ship, read from the two lists of them.

    Most are in scripts/release-files.txt. scripts/build-release-archives.sh names the extra
    files of the stdio archive after the runtime set on its `git archive` command.
    """
    listing, builder = (
        path.read_text() if path.is_file() else ""
        for path in (ROOT / "scripts/release-files.txt", ROOT / "scripts/build-release-archives.sh")
    )
    lines = [line.split() for line in listing.splitlines()]
    patterns = [fields[1] for fields in lines if len(fields) == 2 and fields[0] != "#"]
    for extra in re.findall(r'"\$\{runtime\[@\]\}"((?:[\s\\]+[\w.][\w./-]*)+)', builder):
        patterns.extend(extra.replace("\\", " ").split())
    return patterns


def is_test_file(path):
    return path.startswith("tests/test_") and path.endswith(".py") and path.count("/") == 1


def select(paths):
    """Return (lint_ci, pytest mode, test files, reasons) for the changed paths."""
    paths = sorted({p for p in paths if p})
    lint_ci = False
    tests = set()
    reasons = []
    full = False
    packaged = packaged_patterns()
    for path in paths:
        # The rules below cover packaged code. A packaged document, or any packaged file that is
        # gone, can break the archives without any other test noticing.
        if any(fnmatch.fnmatch(path, p) for p in packaged) and (
            is_doc(path) or not (ROOT / path).is_file()
        ):
            tests.update(ARCHIVE_TESTS)
            reasons.append(f"{path}: shipped in the release archives, run the archive tests")
        if is_doc(path) and not any(fnmatch.fnmatch(path, r[0]) for r in RULES):
            reasons.append(f"{path}: documentation, no tests of its own")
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
                lint_ci = lint_ci or wants_lint_ci
                reasons.append(f"{path}: matches {pattern}")
                for wanted in files:
                    found = expand([wanted])
                    tests.update(found)
                    if not found:
                        # The test file was deleted or renamed: run everything rather than skip it.
                        full = True
                        reasons.append(
                            f"{path}: rule {pattern} names {wanted}, which matches no file, "
                            "run everything"
                        )
                break
        else:
            full = True
            reasons.append(f"{path}: no rule for this path, run everything")
    if full:
        return True, "full", [], reasons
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


PACKAGE = "plane_toolchain"
SRC = f"src/{PACKAGE}/"


def package_imports():
    """Map each package module to the package modules it imports."""
    graph = {}
    for file in sorted((ROOT / SRC).glob("*.py")):
        imported = set()
        for node in ast.walk(ast.parse(file.read_text(), filename=str(file))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            else:
                continue
            for name in names:
                parts = name.split(".")
                if parts[0] == PACKAGE and len(parts) > 1:
                    imported.add(parts[1])
        graph[file.stem] = imported
    return graph


def affected_modules(changed):
    """The changed modules and every package module that imports one of them, transitively."""
    graph = package_imports()
    affected = set(changed)
    grew = True
    while grew:
        grew = False
        for module, imported in graph.items():
            if module not in affected and imported & affected:
                affected.add(module)
                grew = True
    return affected


# Files outside the package and the tests that run package modules. Their own rules above
# say which tests cover them, so a change to a module they reach selects those tests too.
OUTSIDE = ["scripts/**/*", "examples/**/*", "templates/**/*", "skills/**/*"]
# Modules a file starts by a name that the text does not spell out in full.
LAUNCHES = {"templates/project/plane.sh": {"facade", "cli"}}


def named_modules(text):
    """Package modules that a file imports, runs with `-m` or uses by path."""
    names = set(re.findall(rf"\b{PACKAGE}[./](\w+)", text))
    for group in re.findall(rf"from {PACKAGE} import (\([^)]*\)|[^\n]*)", text):
        names.update(re.findall(r"\w+", group))
    return names


def test_reach():
    """Map each test file to the package modules it names, directly or through its helpers."""
    files = {p.stem: p for p in (ROOT / "tests").glob("*.py")}
    texts = {stem: path.read_text() for stem, path in files.items()}
    helpers = {
        stem: set(re.findall(r"^(?:from|import) (test_\w+|support_\w+)", text, re.M)) & set(files)
        for stem, text in texts.items()
    }
    reach = {}
    for stem in files:
        seen, todo, names = set(), [stem], set()
        while todo:
            current = todo.pop()
            if current not in seen:
                seen.add(current)
                names |= named_modules(texts[current])
                todo.extend(helpers[current])
        if is_test_file(f"tests/{stem}.py"):
            reach[f"tests/{stem}.py"] = names
    return reach


def outside_reach():
    """Map each file outside the package that runs package modules to those modules."""
    reach = {}
    for pattern in OUTSIDE:
        for path in ROOT.glob(pattern):
            rel = path.relative_to(ROOT).as_posix()
            if not path.is_file() or rel == "scripts/select-checks.py":
                continue
            try:
                names = named_modules(path.read_text()) | LAUNCHES.get(rel, set())
            except UnicodeDecodeError:
                continue
            if names:
                reach[rel] = names
    return reach


def select_local(paths):
    """Like `select`, but map changed package modules to the tests that reach them."""
    paths = sorted({p for p in paths if p})
    modules, others = set(), []
    for path in paths:
        name = path.removeprefix(SRC)
        if path.startswith(SRC) and "/" not in name and name.endswith(".py"):
            if name == "__init__.py" or not (ROOT / path).is_file():
                return True, "full", [], [f"{path}: package entry or removed module, run all"]
            modules.add(name.removesuffix(".py"))
        else:
            others.append(path)
    lint_ci, mode, tests, reasons = select(others) if others else (False, "none", [], [])
    if mode == "full" or not modules:
        return lint_ci, mode, tests, reasons
    selected = set(tests)
    tests_reach, files_reach = test_reach(), outside_reach()
    for module in sorted(modules):
        affected = affected_modules({module})
        found = {t for t, names in tests_reach.items() if names & affected}
        for rel, names in sorted(files_reach.items()):
            if names & affected:
                wants_lint_ci, file_mode, file_tests, _ = select([rel])
                if file_mode == "full":
                    return True, "full", [], [*reasons, f"{SRC}{module}.py: reached by {rel}"]
                lint_ci = lint_ci or wants_lint_ci
                found.update(file_tests)
        if not found:
            return True, "full", [], [*reasons, f"{SRC}{module}.py: no test reaches it, run all"]
        selected |= found
        reasons.append(f"{SRC}{module}.py: tests for it and the modules importing it")
    return lint_ci, "partial", sorted(selected), reasons


def git_lines(*args):
    result = subprocess.run(  # noqa: S603 - fixed argv
        ["git", *args],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def local_changed_paths(base):
    """Paths that differ from the merge base with `base`, committed or not, or None."""
    try:
        merge_base = git_lines("merge-base", base, "HEAD")[0]
        changed = git_lines("diff", "--name-only", "--no-renames", merge_base, "--")
        untracked = git_lines("ls-files", "--others", "--exclude-standard")
    except (subprocess.CalledProcessError, OSError, IndexError):
        return None
    return sorted(set(changed) | set(untracked))


def validate(values):
    """Exit with an error unless the outputs are a complete, consistent selection.

    A missing or malformed output must never fall through to a lint-only run, because the
    workflow treats anything other than `full` and `partial` as nothing more to run.
    """
    problems = []
    mode = values.get("pytest")
    if mode not in ("none", "partial", "full"):
        problems.append(f"pytest must be none, partial or full, not {mode!r}")
    if values.get("lint_ci") not in ("true", "false"):
        problems.append(f"lint_ci must be true or false, not {values.get('lint_ci')!r}")
    tests = values.get("tests")
    if tests is None:
        problems.append("tests output is missing")
    elif (mode == "partial") != bool(tests.strip()):
        problems.append("tests must name files exactly when pytest is partial")
    if problems:
        sys.exit("check selection is invalid: " + "; ".join(problems))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event", help="GitHub event name (required unless --validate)")
    parser.add_argument("--base", default="", help="PR base SHA, or the push's before SHA")
    parser.add_argument("--head", default="HEAD", help="Head revision (default HEAD)")
    parser.add_argument(
        "--validate",
        action="store_true",
        help="check SELECT_PYTEST, SELECT_LINT_CI and SELECT_TESTS from the environment",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="select tests for local work against --base (default origin/main)",
    )
    args = parser.parse_args(argv)
    if args.validate:
        validate(
            {
                key: os.environ[f"SELECT_{key.upper()}"]
                for key in ("pytest", "lint_ci", "tests")
                if f"SELECT_{key.upper()}" in os.environ
            }
        )
        return
    if args.local:
        base = args.base or "origin/main"
        paths = local_changed_paths(base)
        event = f"local work against {base}"
    elif not args.event:
        parser.error("--event or --local is required")
    else:
        paths = changed_paths(args.event, args.base, args.head)
        event = f"event {args.event}"
    if args.event == "push" and not args.local:
        # A pull request may have passed with a partial run, so the merge to main is the
        # backstop that runs everything and enforces the coverage floor.
        lint_ci, mode, tests = True, "full", []
        print("push: run everything", file=sys.stderr)
    elif paths is None:
        lint_ci, mode, tests = True, "full", []
        print(f"{event}: changes unknown, run everything", file=sys.stderr)
    elif not paths:
        # An empty diff (for example a merge that changes nothing) has nothing to test.
        lint_ci, mode, tests = False, "none", []
        print("no changed paths, lint only", file=sys.stderr)
    else:
        lint_ci, mode, tests, reasons = (select_local if args.local else select)(paths)
        for reason in reasons:
            print(reason, file=sys.stderr)
    print("lint=true")
    print(f"lint_ci={str(lint_ci).lower()}")
    print(f"pytest={mode}")
    print(f"tests={' '.join(tests)}")


if __name__ == "__main__":
    main()
