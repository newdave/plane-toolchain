# Contributing

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability as [SECURITY.md](SECURITY.md) describes, never in a public issue. For questions, see [SUPPORT.md](SUPPORT.md).

Run `mise run setup` and `mise run check` before committing. Work on a branch and submit a pull request. CI must pass before merging. [Checking a change locally](#checking-a-change-locally) explains what `check` runs and how to run everything.

`mise.toml` sets `UV_PYTHON` from the pinned mise Python, so uv builds `.venv` on the same interpreter as CI. Run `mise run setup` after pulling a change to the pin: uv recreates a `.venv` on another version. Run uv through `mise run` or `mise exec`, or with mise activated; a bare shell without mise falls back to any Python that satisfies `requires-python`.

Install the git hooks once per clone with `pre-commit install --hook-type pre-commit --hook-type commit-msg`. A global git template hook usually installs only the pre-commit stage, so without this command the commit-msg check does not run. The hooks run ruff, actionlint, shellcheck, YAML/JSON and private-key checks on commit, and reject AI attribution trailers (`Co-authored-by:` or "Generated with/by" naming an AI tool) in commit messages; human co-authors are fine. Tool versions come from `uv.lock` and `mise.toml`. Pytest stays in `mise run check` and CI.

The default branch is protected by the ruleset in `.github/rulesets/main.json`: pull requests only, the `check` status (posted by GitHub Actions, integration id 15368) must pass on an up-to-date branch, linear history (rebase or squash), and no force-push or deletion. Pull requests may use auto-merge, and merged branches are deleted. The repository owner maintains it with `gh`:

```sh
gh api repos/OWNER/REPO/rulesets                                      # find the ruleset id
gh api -X PUT repos/OWNER/REPO/rulesets/ID --input .github/rulesets/main.json  # update
gh api -X DELETE repos/OWNER/REPO/rulesets/ID                         # roll back
```

Keep changes project-scoped. Never commit credentials, deployment endpoints, private task contents or global agent configuration. Use fictional example identities. Keep hooks enabled.

Plane owns task scope, acceptance, dependencies and status. Keep task status aligned with actual work. Verify each Plane write: a response that returns the stored object is the verification, and a call that returns nothing or fails needs one read (decision [0007](docs/decisions/0007-local-mcp-facade.md)). Planning narratives belong in project Pages. Repository documentation describes shipped behaviour rather than duplicating the backlog.

Unit tests cover validation, normalisation, transport and local controls with a fake MCP session; they make no call to Plane Cloud. Run live commands only with explicit project and task identities.

The Actions examples remain under `examples/github/` so they are not active by default. Keep credentials out of pull-request code and use immutable toolchain revisions.

## Code index

The repository is indexed with [CodeGraph](https://github.com/colbymchenry/codegraph). The index is a local SQLite database in `.codegraph/` that each contributor builds on their own machine, and it is never committed. Only `.codegraph/.gitignore` is tracked, so the database, daemon files and logs stay out of git. A fresh clone has no index: run `codegraph init` once to build it, and `codegraph status` to check it. `.mcp.json` and `.codex/config.toml` register `codegraph serve --mcp` next to the `plane` facade, and `.claude/settings.json` approves both servers, so every Claude Code and Codex session in this repository starts them without a prompt. Then run `codegraph explore "<symbol names or a question>"` to read the relevant source and its callers in one step, and prefer it to searching files by hand.

## The project installer layout

`scripts/install_project.py` is a thin entry script. It puts its own directory first on the import path and calls `main` from the `scripts/plane_install/` package, so the documented commands and the release archive layout are unchanged. The package uses only the Python standard library, because it runs under the system `python3` (3.11 or newer) and not under the uv virtual environment. It must also work from an extracted release, so `scripts/build-release-archives.sh` adds `scripts/plane_install/*.py` to the cloud and self-hosted archives, and `tests/test_release_archives.py` checks that every module ships.

The file set of the release archives lives in one place, `scripts/release-files.txt`, with one `runtime <path>` or `installer <path>` line per file or glob. `scripts/build-release-archives.sh` reads it to build the archives, and `scripts/plane_install/release.py` reads it to deploy the same files into `${XDG_DATA_HOME:-$HOME/.local/share}/plane-mcp-<platform>-v<version>` when a user runs apply or update. When a new file must ship, add it to that list and nowhere else; a test compares the cloud and self-hosted archives with the list. Tests that run apply or update must not write to the real data directory: `tests/conftest.py` sets `XDG_DATA_HOME` to a temporary directory for every test.

Each module covers one concern.

- `constants.py` holds the paths, template text and fixed names the installer writes.
- `kinds.py` holds the file kinds: how each artefact is inserted into a project file and removed again.
- `receipt.py` reads and writes project files, guards paths, records the install receipt and plans what to install.
- `localenv.py` builds `config/local.env` and records the toolchain path. It also loads the session module for the shared env-file parser.
- `apply.py`, `update.py`, `revert.py` and `label.py` implement the commands of those names.
- `skills.py` implements `skills-install`, `skills-uninstall` and `skills-status`.
- `doctor.py` implements the read-only doctor and its `--fix` repairs.
- `key.py` creates, saves and checks the encrypted API key file.
- `cli.py` parses the command line and holds `main`.

Imports run in one direction. The shared modules (`constants`, `kinds`, `receipt` and `localenv`) import none of the command modules; `apply`, `label` and `skills` use `update`; `doctor` uses `update` and `skills`; `key` uses `doctor`; `revert` uses `key`; and `cli` uses every command. Do not add an import that makes two modules depend on each other. The installer tests load the package through `tests/support_installer.py`, which gathers every module's names into one dictionary; to replace a function such as `write` in a test, patch it in the module that calls it, for example `apply.__globals__`. When you add a module, add it to `MODULES` in that helper and give it a rule in `scripts/select-checks.py`.

## Agent skills

The agent skills this repository uses live in `.agents/skills/`. Claude Code finds them through the symlinks in `.claude/skills/`, and Grok Build through `.grok/skills/`. The `plane-tasks` link points at `templates/project/skills/plane-tasks`, so this repository uses the same skill that the installer ships to other projects. `git-commit` comes from `github/awesome-copilot`, and `skills-lock.json` records its source and hash. A skill script is Python like the rest of the repository, so `mise run check` lints it.

### Recognising earlier releases of the skill

The installer recognises earlier copies of the `plane-tasks` skill by SHA-256 digest, so that `update` and `revert` can replace or remove a copy that an earlier release installed. Every version that a release tag has shipped must therefore keep a fixture under `tests/fixtures/` named `plane-tasks-SKILL.md.v<N>`. When you change `templates/project/skills/plane-tasks/SKILL.md`, save the outgoing text as a new fixture, add its LF and CRLF digests to `KNOWN_SKILL_SHA256` in `scripts/plane_install/constants.py`, and add the fixture to the lists in `tests/test_project_install.py` and `tests/test_project_update.py`. Then add an entry to `tests/fixtures/plane-tasks-skill-releases.json`, which records each fixture, its digest and the tags that shipped it. The section files beside `SKILL.md` are tracked separately: when you change a released section file, add the outgoing file's LF and CRLF digests under its name in `KNOWN_SKILL_SECTION_SHA256`, so that `update` replaces an unchanged earlier copy. When you add a section file, add its name to `SKILL_SECTIONS` in the same module and a pointer to it in `SKILL.md`; `tests/test_project_skill.py` fails when a file in the skill directory is missing from either. `tests/test_skill_release_manifest.py` compares the skill in every release tag with that manifest and fails when a tag carries a version without a fixture. It needs no network access. It reads the tags from the local checkout and skips itself when the checkout has none, which is the case in a shallow clone, so run `git fetch --tags` first when you want the check to run. The self-hosted skill `templates/project/skills/plane-tasks-selfhosted/SKILL.md` is recognised the same way through `KNOWN_SELFHOSTED_SKILL_SHA256`, the fixtures named `plane-tasks-selfhosted-SKILL.md.v<N>` and the manifest `tests/fixtures/plane-tasks-selfhosted-skill-releases.json`. Unlike the cloud list, the self-hosted list holds only digests that differ from the current template, because the current text is recognised by comparison. When you change the self-hosted skill, add the outgoing text as a new fixture, add its LF and CRLF digests to the list and add a manifest entry. `tests/test_skill_release_manifest.py` compares the self-hosted skill in every release tag with its manifest in the same way.

## Landing a branch

`mise run git:land-pr` lands a branch on `main` through its pull request. Commit everything in the branch first, then run it from the branch's worktree, or pass the branch name: `mise run git:land-pr -- worktree-my-change`. The task refuses to start if the branch worktree has uncommitted changes, if a merge or rebase is in progress in the main checkout, or if `origin` has commits on the branch that the local branch lacks.

The task brings the branch up to date by merging `origin/main` into it, because the branch rules require an up-to-date branch. It never rebases or force-pushes. If that merge would conflict, it stops and asks you to merge and resolve the conflicts yourself. It then pushes the branch, opens a pull request with `gh pr create --fill` or reuses the open one, waits for the `ci` workflow run on the pushed commit, and squash-merges the pull request pinned to that commit, so a later push cannot slip into the merge. If `main` moves while the run is in progress, GitHub refuses the merge because the branch is no longer up to date, so the task merges `origin/main` into the branch again, pushes, and waits for the new run, up to three attempts in all (`GIT_LAND_PR_ATTEMPTS`). If the run fails, or GitHub refuses the merge for any other reason, the pull request, the branch and its worktree are kept.

After the merge the task removes the branch's worktree, deletes the local branch and, if GitHub kept it, the remote branch, and fast-forwards the main checkout when it is on `main` and has no conflicting local changes. Pass `--gates 'lint test'` to run those mise tasks in the branch worktree before the push; by default it runs none, because CI checks the pull request. `GIT_LAND_PR_TIMEOUT` (default 900 seconds) limits each wait, and `GIT_LAND_PR_POLL` (default 10 seconds) sets how often it checks.

## Releases and the release dry run

Releases come from [release-please](https://github.com/googleapis/release-please), configured by `release-please-config.json` and `.release-please-manifest.json`. Commit titles follow Conventional Commits (`feat:`, `fix:`, `docs:`, and `!` or a `BREAKING CHANGE:` footer for breaking changes). Squash merges use the pull request title when the branch has several commits, so write that title in the same form: release-please ignores commits it cannot parse, and they never reach the changelog. CI therefore fails a pull request whose title, or whose only commit, is not a Conventional Commit title, and the failure message shows an example. After `check` passes on a push to `main`, `ci.yml` calls `release.yml`. That keeps one release pull request open, which bumps the version in `pyproject.toml` and `uv.lock` and writes the `CHANGELOG.md` section. Before 1.0 a `feat` raises the minor version and a `fix` the patch. Merging the release pull request declares a draft release and tags the release commit with `vX.Y.Z` at once. The tag has to exist so that release-please can find the previous release when it builds the next release pull request; without it, the changelog lists the whole history. The draft stays invisible to users until it is published. The `publish` job requires the release commit to be on the default branch and to match the `pyproject.toml` version, requires a successful `check` run from GitHub Actions on that commit, resolves the release tag (following an annotated tag to its commit) and requires it to point at that same commit before it builds the archives, attaches the archives, adds the `Pin:` line and publishes the release. Do not edit the release pull request's version or changelog by hand; fix the commit titles instead. Only the release and publish jobs hold write permissions.

By default release-please opens the release pull request with `GITHUB_TOKEN`, so the pull request belongs to `github-actions[bot]`. GitHub holds the pull request's own CI run until someone with write access approves it, and that held run blocks the merge. `release.yml` therefore dispatches `ci.yml` on the release branch to post a green `check`, but a maintainer still has to re-run the held run, for example with `gh run rerun <run-id>`, before the merge is allowed.

To remove that manual step, store a token in the repository secret `RELEASE_PLEASE_TOKEN`. Use a fine-grained personal access token that can reach only this repository, with read and write access to *Contents*, *Pull requests* and *Issues*. Save it with `gh secret set RELEASE_PLEASE_TOKEN`, which prompts for the value, so the token never appears in your shell history. When the secret exists, release-please opens the release pull request under that token's owner, the pull request starts CI like any other, and `release.yml` skips the dispatch. Renew the token before it expires; when it is missing or empty, the workflow falls back to `GITHUB_TOKEN` and the manual re-run.

The repository setting *Allow GitHub Actions to create and approve pull requests* must stay on for the `GITHUB_TOKEN` fallback. A failed `publish` leaves an unpublished draft release: fix the cause and re-run the job.

Each release attaches three versioned ZIP files. Choose `plane-mcp-cloud` to connect a project to Plane Cloud through the local stdio server and an API key, `plane-mcp-selfhosted` for a Plane you run yourself behind owner-managed HTTPS MCP entries, or `plane-mcp-stdio` to run the local facade on its own. Extract the ZIP and follow its `INSTALL.md`. The cloud and self-hosted bundles include the reversible project installer and the platform skill templates it loads. The stdio bundle includes the server source, its dependency lockfile and the Claude and Codex launch configurations. The build script refuses to produce any archive that lists a local settings file, an environment file or an encrypted key file, so release archives never contain secrets.

To inspect the assets before releasing, run `bash scripts/build-release-archives.sh dist` from the repository root. The script packages allowlisted paths from the current Git commit.

Dry run on a scratch fork (never on the real repository):

1. Fork, enable Actions and allow Actions to create pull requests. Merge a `fix:` commit to the fork's default branch.
2. Expect a release pull request with the next patch version, a generated changelog section and a green `check`. Merge it.
3. Expect a published release with three ZIP files, a `Pin:` line and a tag on the merge commit.
4. Negative test: remove the `check` job's success (for example fail a test on the release branch) and merge anyway. Expect `publish` to fail with "no successful 'check' run" and the release to stay an unpublished draft.
5. Negative test: move or delete the draft's tag before the publish job runs. Expect `publish` to fail with a message naming the tag, before any archive is built, and the release to stay an unpublished draft.

Run a subset of tests with `mise run test:partial -- tests/test_x.py`. `mise run test` (and so `mise run check:full`) enforces the 96% coverage floor over the whole suite, so a subset run through it fails the floor.

## What CI runs for a change

The `check` job in `ci.yml` always runs and always reports a result, because the ruleset requires it and the release `publish` job looks for a green `check` on the release commit. What changes is the work inside it. The step `Select checks` runs `scripts/select-checks.py`, which reads the changed paths and decides which checks follow. For a pull request it compares the pull request base with the merge commit, and for a push to `main` it runs everything without looking at the diff.

The selection step writes its result straight to `$GITHUB_OUTPUT` rather than through a pipe, so a failing selector fails the step and therefore the required `check`. The next step, `Validate the selection`, runs `scripts/select-checks.py --validate` and fails the job when the `pytest`, `lint_ci` or `tests` output is missing or invalid, or when `partial` names no test files. A missing output can therefore never be mistaken for a lint-only run.

The ruff lint always runs. Documentation-only changes run nothing else. Documentation means Markdown files at the top level, under `docs/` or directly in `.github/`, plus `LICENSE` and `.github/ISSUE_TEMPLATE/`. The exceptions are `CHANGELOG.md`, which `tests/test_version.py` reads to compare the released version with `pyproject.toml` and so runs that file alone, `docs/github-actions.md` and the `docs/decisions/0002-*` record, which tests read, so those also run `tests/test_github_actions.py`. `docs/agent-workflow.md` is read by `tests/test_project_skill.py`, so it runs that file.

Changes with a known, narrow effect run only the tests that cover them, without the coverage floor:

- Workflow files, rulesets and the actionlint and zizmor configuration run `mise run lint:ci` and the tests in `tests/test_ci_config.py` and `tests/test_release_config.py`. Changes to `release.yml` also run `tests/test_release_archives.py`, and changes to workflows or actions in `.github/actions/` also run the GitHub evidence and action tests.
- Changes under `scripts/plane_install/`, `scripts/install_project.py`, `tests/support_installer.py`, everything under `templates/` and, if they exist, `apply.sh` and `update.sh` run installer tests. A change to a shared installer module (`constants`, `kinds`, `receipt`, `apply`, `revert`, `cli` or `__init__`), to the entry script or to `templates/` runs every `tests/test_project_*.py` file, and also `tests/test_release_archives.py`, because the release archives contain the installer. A change to one command module (`key`, `skills`, `update`, `doctor`, `label` or `localenv`) runs only the tests for that command and for the commands that call it. Changes under `templates/` also run `tests/test_facade.py` and `tests/test_session.py`, because those tests start `templates/project/plane.sh` as their launcher.
- `scripts/build-release-archives.sh` runs `tests/test_release_archives.py`.
- The remaining scripts under `scripts/` and the files under `examples/github/` run the test files named for them in the `RULES` table of the selection script.
- A changed test file under `tests/` runs that file. A removed test file runs everything.

Everything else runs the whole `mise run check:full`, which is the only run that enforces the 96% coverage floor. That includes `src/`, `pyproject.toml`, `uv.lock`, `mise.toml`, `.pre-commit-config.yaml`, the release-please files, `tests/conftest.py`, test fixtures, the selection script itself and any path that the rules do not mention. Release pull requests from release-please change `pyproject.toml` and `uv.lock`, so they run the whole suite. The job also runs everything for every push to `main`, because a pull request may have passed with a partial run and the merge is the backstop that enforces the coverage floor. It runs everything for a manual `workflow_dispatch`, for a push whose previous commit is missing or all zeros, and whenever the diff cannot be computed. When a change touches several areas, the job runs the union of their checks, and one unmapped path is enough to select the whole suite.

To add a path to the mapping, edit `RULES` in `scripts/select-checks.py` and add a case to `tests/test_select_checks.py`.

## Checking a change locally

`mise run check` runs `mise run lint` and `mise run lint:ci` in full, and then only the tests that your change needs, through `mise run test:partial`. It does not enforce the coverage floor, because only the whole suite can meet it. The pull request's CI run, or `mise run check:full`, enforces it.

The change is everything that differs from the merge base of your branch with `origin/main`: commits on the branch, staged and unstaged edits, and untracked files that git does not ignore. Run `git fetch` first if `origin/main` is out of date. To compare with another revision, run `python3 scripts/select-checks.py --local --base <revision>` and pass the test files it prints to `mise run test:partial`.

The tests are chosen by the same rules that CI uses, described above, with one addition for a changed module under `src/plane_toolchain/`. The script first finds every package module that imports the changed module, directly or through other modules. It then selects every test file that imports one of those modules, runs it with `python -m` or names its file path, including through the test helpers it imports, such as `tests/test_cli.py` and `tests/support_installer.py`. Files under `scripts/`, `examples/` and `templates/` that run one of those modules, such as the launcher `templates/project/plane.sh`, also add the tests that their own rules select. Because `cli.py` and the launcher reach most modules, a change to a widely used module can still select most of the suite. CI does not use this mapping and still runs the whole suite for source changes.

The local check runs the whole suite, still without the coverage floor, when the change includes a path that no rule covers, `src/plane_toolchain/__init__.py`, a removed module, a module that no test reaches, or a module that an unmapped file runs, and when `origin/main` cannot be found. When nothing has changed, or only documentation has changed, it runs the linters and no tests.

Run `mise run check:full` to lint everything and run the whole suite with the 96% coverage floor, exactly as CI does for a push to `main`.
