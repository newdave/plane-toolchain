# Contributing

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability as [SECURITY.md](SECURITY.md) describes, never in a public issue. For questions, see [SUPPORT.md](SUPPORT.md).

Run `mise run setup` and `mise run check` before committing. Work on a branch and submit a pull request. CI must pass before merging.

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

## Releases and the release dry run

Releases come from [release-please](https://github.com/googleapis/release-please), configured by `release-please-config.json` and `.release-please-manifest.json`. Commit titles follow Conventional Commits (`feat:`, `fix:`, `docs:`, and `!` or a `BREAKING CHANGE:` footer for breaking changes). Squash merges use the pull request title when the branch has several commits, so write that title in the same form: release-please ignores commits it cannot parse, and they never reach the changelog. After `check` passes on a push to `main`, `ci.yml` calls `release.yml`. That keeps one release pull request open, which bumps the version in `pyproject.toml` and `uv.lock` and writes the `CHANGELOG.md` section. Before 1.0 a `feat` raises the minor version and a `fix` the patch. Merging the release pull request declares a draft release. The `publish` job then requires the release commit to be on the default branch and to match the `pyproject.toml` version, requires a successful `check` run from GitHub Actions on that commit, attaches the archives, adds the `Pin:` line and publishes the release, which creates the `vX.Y.Z` tag. Do not edit the release pull request's version or changelog by hand; fix the commit titles instead. Only the release and publish jobs hold write permissions.

Pull requests the workflow opens with `GITHUB_TOKEN` start no workflows, so `release.yml` dispatches `ci.yml` on the release branch to post the required `check`. The repository setting *Allow GitHub Actions to create and approve pull requests* must stay on. A failed `publish` leaves a draft release and no tag: fix the cause and re-run the job.

Each release attaches three versioned ZIP files. Choose `plane-mcp-cloud` to connect a project to Plane Cloud through the local stdio server and an API key, `plane-mcp-selfhosted` for a Plane you run yourself behind owner-managed HTTPS MCP entries, or `plane-mcp-stdio` to run the local facade on its own. Extract the ZIP and follow its `INSTALL.md`. The cloud and self-hosted bundles include the reversible project installer and the platform skill templates it loads. The stdio bundle includes the server source, its dependency lockfile and the Claude and Codex launch configurations. The build script refuses to produce any archive that lists a local settings file, an environment file or an encrypted key file, so release archives never contain secrets.

To inspect the assets before releasing, run `bash scripts/build-release-archives.sh dist` from the repository root. The script packages allowlisted paths from the current Git commit.

Dry run on a scratch fork (never on the real repository):

1. Fork, enable Actions and allow Actions to create pull requests. Merge a `fix:` commit to the fork's default branch.
2. Expect a release pull request with the next patch version, a generated changelog section and a green `check`. Merge it.
3. Expect a published release with three ZIP files, a `Pin:` line and a tag on the merge commit.
4. Negative test: remove the `check` job's success (for example fail a test on the release branch) and merge anyway. Expect `publish` to fail with "no successful 'check' run", a draft release and no tag.

Run a subset of tests with `uv run pytest -q tests/test_x.py`. `mise run test` (and so `mise run check`) enforces the 96% coverage floor over the whole suite, so a subset run through it fails the floor.
