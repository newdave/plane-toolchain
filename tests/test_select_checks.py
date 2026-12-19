"""CI runs only the checks the changed paths need, and everything when unsure."""

import importlib.util
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/select-checks.py"
spec = importlib.util.spec_from_file_location("select_checks", SCRIPT)
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)


def pick(*paths):
    lint_ci, mode, tests, _ = sel.select(list(paths))
    return lint_ci, mode, tests


@pytest.mark.parametrize(
    "path",
    [
        "CONTRIBUTING.md",
        "docs/architecture.md",
        "docs/decisions/0007-local-mcp-facade.md",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/pull_request_template.md",
    ],
)
def test_documentation_only_selects_no_pytest_and_no_workflow_lint(path):
    assert pick(path) == (False, "none", [])


@pytest.mark.parametrize(
    "path",
    [".github/workflows/ci.yml", ".github/rulesets/main.json", ".github/zizmor.yml"],
)
def test_workflow_files_select_workflow_lint_and_config_tests(path):
    lint_ci, mode, tests = pick(path)
    assert (lint_ci, mode) == (True, "partial")
    assert {"tests/test_ci_config.py", "tests/test_release_config.py"} <= set(tests)


def test_release_workflow_also_selects_the_archive_tests():
    assert "tests/test_release_archives.py" in pick(".github/workflows/release.yml")[2]


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "LICENSE",
        "docs/project-install.md",
        "docs/cli.md",
        "docs/facade.md",
        "docs/configuration.md",
    ],
)
def test_a_packaged_document_selects_the_archive_and_deployment_tests(path):
    _, mode, tests = pick(path)
    assert mode == "partial"
    assert set(sel.ARCHIVE_TESTS) <= set(tests)


def test_the_packaged_list_covers_every_document_the_archive_builder_names():
    builder = (ROOT / "scripts/build-release-archives.sh").read_text()
    command = builder[builder.rindex("\ngit archive ") :].split("\n\n")[0]
    documents = {word for word in command.split() if word.endswith(".md") and "$" not in word}
    assert documents
    assert documents <= set(sel.packaged_patterns())


def test_a_removed_packaged_file_selects_the_archive_tests(tmp_path, monkeypatch):
    for name in (*sel.ARCHIVE_TESTS, "tests/test_session.py", "scripts/release-files.txt"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("installer docs/guide.md\ninstaller examples/*.yml\n")
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    monkeypatch.setattr(sel, "RULES", [("examples/*", False, ["tests/test_session.py"])])
    assert pick("docs/guide.md") == (False, "partial", sorted(sel.ARCHIVE_TESTS))
    assert set(sel.ARCHIVE_TESTS) < set(pick("examples/gone.yml")[2])
    assert pick("docs/other.md") == (False, "none", [])


@pytest.mark.parametrize("stale", ["tests/test_gone.py", "tests/test_gone_*.py"])
def test_a_rule_pattern_without_matches_runs_everything_and_is_named(monkeypatch, stale):
    rule = ("docs/reference.md", False, ["tests/test_docs_facts.py", stale])
    monkeypatch.setattr(sel, "RULES", [rule])
    lint_ci, mode, tests, reasons = sel.select(["docs/reference.md"])
    assert (lint_ci, mode, tests) == (True, "full", [])
    assert any(stale in reason and "matches no file" in reason for reason in reasons)


def test_every_pattern_in_the_rules_matches_a_test_file():
    patterns = {wanted for _, _, files in sel.RULES for wanted in files} | set(sel.ARCHIVE_TESTS)
    assert [wanted for wanted in sorted(patterns) if not sel.expand([wanted])] == []


def test_installer_and_templates_select_the_project_tests():
    for path in ("scripts/install_project.py", "templates/project/AGENTS.md"):
        _, mode, tests = pick(path)
        assert mode == "partial"
        assert "tests/test_project_install.py" in tests
    assert pick("templates/project/plane.sh")[0] is True


def test_every_installer_module_selects_partial_tests_that_exist():
    modules = sorted((ROOT / "scripts/plane_install").glob("*.py"))
    assert modules
    for module in modules:
        _, mode, tests = pick(module.relative_to(ROOT).as_posix())
        assert mode == "partial", module.name
        assert tests, module.name
        assert all((ROOT / test).is_file() for test in tests), module.name


@pytest.mark.parametrize(
    ("module", "own_test"),
    [
        ("key", "tests/test_project_key_prompt.py"),
        ("skills", "tests/test_project_skill.py"),
        ("update", "tests/test_project_update.py"),
        ("doctor", "tests/test_project_doctor.py"),
        ("label", "tests/test_project_selfhosted.py"),
        ("localenv", "tests/test_project_env_parser.py"),
    ],
)
def test_installer_command_modules_select_their_own_tests_only(module, own_test):
    _, mode, tests = pick(f"scripts/plane_install/{module}.py")
    assert mode == "partial"
    assert own_test in tests
    assert "tests/test_project_*.py" not in tests
    assert len(tests) < len(list((ROOT / "tests").glob("test_project_*.py")))
    assert "tests/test_release_archives.py" not in tests


def test_shared_installer_modules_select_every_installer_test_and_the_archives():
    for name in ("constants", "kinds", "receipt", "apply", "revert", "cli", "__init__"):
        _, mode, tests = pick(f"scripts/plane_install/{name}.py")
        assert mode == "partial"
        assert {"tests/test_project_install.py", "tests/test_release_archives.py"} <= set(tests)
    assert pick("tests/support_installer.py")[1:] == (
        "partial",
        sel.expand(["tests/test_project_*.py"]),
    )


def test_launcher_and_agent_workflow_select_the_tests_that_read_them():
    _, mode, tests = pick("templates/project/plane.sh")
    assert mode == "partial"
    assert {"tests/test_facade.py", "tests/test_session.py"} <= set(tests)
    assert pick("docs/agent-workflow.md") == (False, "partial", ["tests/test_project_skill.py"])


def test_archive_script_selects_the_archive_tests():
    assert pick("scripts/build-release-archives.sh") == (
        True,
        "partial",
        ["tests/test_release_archives.py"],
    )


def test_changed_test_file_runs_that_file_only():
    assert pick("tests/test_ids.py") == (False, "partial", ["tests/test_ids.py"])


def test_removed_test_file_runs_everything():
    assert pick("tests/test_gone_for_good.py")[1] == "full"


def test_mixed_changes_take_the_union():
    lint_ci, mode, tests = pick("README.md", ".github/workflows/ci.yml", "tests/test_ids.py")
    assert (lint_ci, mode) == (True, "partial")
    assert {"tests/test_ci_config.py", "tests/test_ids.py"} <= set(tests)


@pytest.mark.parametrize(
    "path",
    [
        "src/plane_toolchain/cli.py",
        "pyproject.toml",
        "uv.lock",
        "mise.toml",
        ".pre-commit-config.yaml",
        "release-please-config.json",
        ".release-please-manifest.json",
        "scripts/select-checks.py",
        "tests/conftest.py",
        "tests/fixtures/anything.json",
        "something/nobody/mapped.txt",
        "notes/extra.md",
    ],
)
def test_source_dependency_and_unknown_paths_run_everything(path):
    assert pick(path)[1] == "full"


def test_unknown_path_overrides_a_docs_change():
    assert pick("README.md", "brand-new-dir/file.txt")[1] == "full"


def test_release_pull_request_runs_the_full_suite():
    # release-please edits the version in pyproject.toml and uv.lock.
    paths = ("CHANGELOG.md", ".release-please-manifest.json", "pyproject.toml", "uv.lock")
    assert pick(*paths)[1] == "full"


def test_every_mapped_test_file_exists():
    for _, _, files in sel.RULES:
        assert sel.expand(files), files


def run_main(capsys, *argv):
    sel.main(list(argv))
    return dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize(
    "argv",
    [
        ("--event", "workflow_dispatch"),
        ("--event", "workflow_dispatch", "--base", "a" * 40),
        ("--event", "push", "--base", "0" * 40),
        ("--event", "push", "--base", ""),
        ("--event", "push", "--base", "f" * 40),  # not in the history, so the diff fails
        ("--event", "pull_request", "--base", "e" * 40),
    ],
)
def test_manual_zero_missing_and_unknown_base_run_everything(capsys, argv):
    out = run_main(capsys, *argv)
    assert (out["lint"], out["lint_ci"], out["pytest"], out["tests"]) == (
        "true",
        "true",
        "full",
        "",
    )


def test_diff_between_commits_selects_from_the_changed_paths(tmp_path, capsys, monkeypatch):
    def run(*args):
        return subprocess.run(  # noqa: S603 - fixed local fixture
            args, cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    run("git", "init", "-q")
    run("git", "config", "user.email", "t@example.com")
    run("git", "config", "user.name", "t")
    run("git", "config", "commit.gpgsign", "false")
    (tmp_path / "a.txt").write_text("a")
    run("git", "add", "a.txt")
    run("git", "commit", "-qm", "base")
    base = run("git", "rev-parse", "HEAD")
    (tmp_path / "README.md").write_text("docs")
    run("git", "add", "README.md")
    run("git", "commit", "-qm", "docs")
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    for event in ("pull_request", "push"):
        out = run_main(capsys, "--event", event, "--base", base)
        if event == "pull_request":
            assert (out["lint_ci"], out["pytest"]) == ("false", "none")
        else:
            # Every push to main runs the whole suite, whatever the diff.
            assert (out["lint_ci"], out["pytest"]) == ("true", "full")


def test_ci_workflow_selects_checks_and_always_reports():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    steps = ci["jobs"]["check"]["steps"]
    select = next(s for s in steps if s.get("id") == "select")
    assert "scripts/select-checks.py" in select["run"]
    assert "${{" not in select["run"]
    # The job itself is never conditional: the required `check` must always conclude.
    assert "if" not in ci["jobs"]["check"]
    by_name = {s["name"]: s for s in steps if "name" in s}
    assert by_name["Check everything"]["run"] == "mise run check:full"
    assert by_name["Check everything"]["if"] == "steps.select.outputs.pytest == 'full'"
    partial = by_name["Run the selected tests"]
    assert "test:partial" in partial["run"]
    assert "${{" not in partial["run"]
    mise = (ROOT / "mise.toml").read_text()
    assert "--no-cov" in mise.split('[tasks."test:partial"]')[1].split("[tasks.")[0]
    # The full run, and so the coverage floor, stays in `check:full`.
    full = mise.split('[tasks."check:full"]')[1].split("[tasks.")[0]
    assert 'depends = ["lint", "lint:ci", "test"]' in full


def test_changelog_selects_the_version_test_without_broadening_docs_runs():
    assert pick("CHANGELOG.md") == (False, "partial", ["tests/test_version.py"])
    assert pick("CHANGELOG.md", "CONTRIBUTING.md") == (False, "partial", ["tests/test_version.py"])
    assert pick("CONTRIBUTING.md") == (False, "none", [])


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"pytest": "", "lint_ci": "true", "tests": ""},
        {"pytest": "bogus", "lint_ci": "true", "tests": ""},
        {"pytest": "none", "lint_ci": "yes", "tests": ""},
        {"pytest": "none", "lint_ci": "", "tests": ""},
        {"pytest": "partial", "lint_ci": "false", "tests": ""},
        {"pytest": "full", "lint_ci": "true", "tests": "tests/test_x.py"},
    ],
)
def test_validate_rejects_missing_or_invalid_outputs(values):
    with pytest.raises(SystemExit):
        sel.validate(values)


@pytest.mark.parametrize(
    "values",
    [
        {"pytest": "none", "lint_ci": "false", "tests": ""},
        {"pytest": "partial", "lint_ci": "true", "tests": "tests/test_a.py tests/test_b.py"},
        {"pytest": "full", "lint_ci": "true", "tests": ""},
    ],
)
def test_validate_accepts_selector_outputs(values):
    sel.validate(values)


def test_validate_flag_reads_the_environment(monkeypatch):
    for key in ("SELECT_PYTEST", "SELECT_LINT_CI", "SELECT_TESTS"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(SystemExit):
        sel.main(["--validate"])
    monkeypatch.setenv("SELECT_PYTEST", "full")
    monkeypatch.setenv("SELECT_LINT_CI", "true")
    monkeypatch.setenv("SELECT_TESTS", "")
    sel.main(["--validate"])


def test_ci_fails_on_selector_failure_and_validates_outputs():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    steps = ci["jobs"]["check"]["steps"]
    select = next(s for s in steps if s.get("id") == "select")
    # A pipe to tee would hide the selector's exit status behind tee's.
    assert "|" not in select["run"].replace("||", "")
    assert '>> "$GITHUB_OUTPUT"' in select["run"]
    ids = [s.get("id") for s in steps]
    validate = steps[ids.index("select") + 1]
    assert "--validate" in validate["run"]
    assert "if" not in validate
    assert validate["env"]["SELECT_PYTEST"] == "${{ steps.select.outputs.pytest }}"


def test_local_check_runs_linters_and_the_locally_selected_tests():
    mise = (ROOT / "mise.toml").read_text()
    check = mise.split("[tasks.check]")[1].split("[tasks.")[0]
    assert 'depends = ["lint", "lint:ci"]' in check
    assert "scripts/select-checks.py --local" in check
    assert '"test"' not in check
    assert "mise run test:partial --" in check


def git_repo(path):
    def run(*args):
        return subprocess.run(  # noqa: S603 - fixed local fixture
            ["git", *args],  # noqa: S607
            cwd=path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    run("init", "-q", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    run("config", "commit.gpgsign", "false")
    return run


def test_local_paths_cover_commits_staged_unstaged_and_untracked(tmp_path, monkeypatch):
    run = git_repo(tmp_path)
    for name in ("committed", "staged", "unstaged"):
        (tmp_path / name).write_text("a")
    run("add", ".")
    run("commit", "-qm", "base")
    run("switch", "-qc", "work")
    (tmp_path / "committed").write_text("b")
    run("commit", "-qam", "work")
    (tmp_path / "staged").write_text("b")
    run("add", "staged")
    (tmp_path / "unstaged").write_text("b")
    (tmp_path / "untracked").write_text("b")
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    assert sel.local_changed_paths("main") == ["committed", "staged", "unstaged", "untracked"]
    # An unknown base cannot be compared, so the caller runs everything.
    assert sel.local_changed_paths("origin/main") is None


def test_local_mode_without_a_base_runs_everything(tmp_path, capsys, monkeypatch):
    git_repo(tmp_path)
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    out = run_main(capsys, "--local")
    assert (out["lint_ci"], out["pytest"], out["tests"]) == ("true", "full", "")


def test_local_mode_with_no_changes_runs_no_tests(tmp_path, capsys, monkeypatch):
    run = git_repo(tmp_path)
    (tmp_path / "a").write_text("a")
    run("add", "a")
    run("commit", "-qm", "base")
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    out = run_main(capsys, "--local", "--base", "main")
    assert (out["pytest"], out["tests"]) == ("none", "")


def package(tmp_path, modules, tests):
    src = tmp_path / "src/plane_toolchain"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("")
    for name, body in modules.items():
        (src / f"{name}.py").write_text(body)
    (tmp_path / "tests").mkdir()
    for name, body in tests.items():
        (tmp_path / f"tests/{name}").write_text(body)


def test_local_source_change_runs_tests_for_the_module_and_its_importers(tmp_path, monkeypatch):
    package(
        tmp_path,
        {
            "base": "",
            "middle": "from plane_toolchain.base import x\n",
            "top": "def f():\n    from plane_toolchain import middle\n",
            "other": "",
        },
        {
            "test_base.py": "from plane_toolchain.base import x\n",
            "test_top.py": "from plane_toolchain import top, other\n",
            "test_path.py": 'ROOT / "src/plane_toolchain/base.py"\n',
            "test_other.py": "import plane_toolchain.other\n",
        },
    )
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    lint_ci, mode, tests, _ = sel.select_local(["src/plane_toolchain/base.py", "README.md"])
    assert (lint_ci, mode) == (False, "partial")
    assert tests == ["tests/test_base.py", "tests/test_path.py", "tests/test_top.py"]
    # CI keeps running everything for the same change.
    assert sel.select(["src/plane_toolchain/base.py"])[1] == "full"


@pytest.mark.parametrize(
    "path",
    [
        "src/plane_toolchain/__init__.py",
        "src/plane_toolchain/gone.py",
        "src/plane_toolchain/untested.py",
        "pyproject.toml",
    ],
)
def test_local_source_change_without_a_known_test_runs_everything(tmp_path, monkeypatch, path):
    package(tmp_path, {"untested": ""}, {"test_x.py": ""})
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    assert sel.select_local([path])[1] == "full"


def test_local_mode_keeps_the_ci_rules_for_other_paths():
    assert sel.select_local(["tests/test_version.py"])[1:3] == (
        "partial",
        ["tests/test_version.py"],
    )
    assert sel.select_local(["CONTRIBUTING.md"])[1] == "none"


def test_local_source_change_follows_test_helpers_and_multiline_imports(tmp_path, monkeypatch):
    package(
        tmp_path,
        {"cli": "", "write": ""},
        {
            "test_cli.py": "from plane_toolchain.cli import main\n",
            "test_commands.py": "from test_cli import run\n",
            "test_write.py": "from plane_toolchain import (\n    other,\n    write,\n)\n",
        },
    )
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    assert sel.select_local(["src/plane_toolchain/cli.py"])[2] == [
        "tests/test_cli.py",
        "tests/test_commands.py",
    ]
    assert sel.select_local(["src/plane_toolchain/write.py"])[2] == ["tests/test_write.py"]


def test_local_source_change_selects_the_tests_of_files_that_run_it(tmp_path, monkeypatch):
    package(
        tmp_path,
        {"facade": "", "settings": ""},
        {"test_facade.py": "import plane_toolchain.facade"},
    )
    (tmp_path / "templates/project").mkdir(parents=True)
    (tmp_path / "templates/project/plane.sh").write_text("run_toolchain facade\n")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/unmapped.py").write_text("from plane_toolchain.settings import x\n")
    for name in ("test_project_a.py", "test_session.py", "test_release_archives.py"):
        (tmp_path / f"tests/{name}").write_text("")
    monkeypatch.setattr(sel, "ROOT", tmp_path)
    # The launcher starts the facade without naming the module in full.
    tests = sel.select_local(["src/plane_toolchain/facade.py"])[2]
    assert {"tests/test_facade.py", "tests/test_project_a.py", "tests/test_session.py"} <= set(
        tests
    )
    # A file that no rule covers runs everything when it reaches the changed module.
    assert sel.select_local(["src/plane_toolchain/settings.py"])[1] == "full"


def test_local_mapping_reaches_modules_through_the_real_launcher_and_helpers():
    reach = sel.outside_reach()
    assert {"facade", "cli", "session", "config"} <= reach["templates/project/plane.sh"]
    assert "cli" in sel.test_reach()["tests/test_module_commands.py"]
