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

The `release` workflow runs when a `v*.*.*` tag is pushed. It requires the tag to be on the default branch and to match the `pyproject.toml` version, requires a `CHANGELOG.md` section for the version, and requires a successful `check` run from GitHub Actions on the tagged commit before it creates the release. Only the gate and release steps hold `GH_TOKEN`.

Each release attaches three versioned ZIP files. Choose `plane-mcp-cloud` for hosted OAuth, `plane-mcp-selfhosted` for an owner-managed remote server, or `plane-mcp-stdio` for the local facade. Extract the ZIP and follow its `INSTALL.md`. The two remote bundles include the reversible project installer and the platform skill templates it loads. The stdio bundle includes the server source, its dependency lockfile and the Claude and Codex launch configurations.

To inspect the assets before tagging, run `bash scripts/build-release-archives.sh dist` from the repository root. The script packages allowlisted paths from the current Git commit.

Dry run on a scratch fork (never on the real repository):

1. Fork, then enable Actions. Merge a version bump and its CHANGELOG section to the fork's default branch and wait for `check` to pass.
2. Push the tag `vX.Y.Z`. Expect the release to be created with the notes and a `Pin:` line.
3. Negative test: tag a commit whose `check` is red, still running or absent (for example a commit pushed with CI skipped). Expect the gate step to fail with "no successful 'check' run" and no release.
4. If a tag is pushed before CI finishes, re-run the workflow once `check` has passed.

Run a subset of tests with `uv run pytest -q tests/test_x.py`. `mise run test` (and so `mise run check`) enforces the 96% coverage floor over the whole suite, so a subset run through it fails the floor.
