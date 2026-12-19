# Reference

These tables list the entry points, launcher modes, installer commands, exit codes, environment variables and facade tools of plane-toolchain. Use them to look something up. Each table links to the page that explains it.

## Entry points

| Entry point | Where it exists | What it starts |
| --- | --- | --- |
| `.plane/plane.sh` | An installed project | The launcher. It runs the facade, the CLI, the session reader, the installer's `doctor` and `skills` operations and the enable switch. See [launcher modes](#launcher-modes). |
| `templates/project/plane.sh` | This repository | The same launcher, run in place. The checkout is then both the project and the toolchain. |
| `python -m plane_toolchain.facade` | The toolchain | The local stdio MCP server. It takes the project settings and `PLANE_API_KEY` from its environment, so start it through the launcher with `plane.sh mcp`. |
| `python -m plane_toolchain.facade --check-contract` | The toolchain | A read-only comparison of the hosted tool listing with the names and arguments the core uses. It prints a JSON status and exits 1 on drift. See [contract check](facade.md#contract-check-and-registration). |
| `python -m plane_toolchain.cli` | The toolchain | The `plane` command-line interface. See the [CLI reference](cli.md). No `plane` executable is installed on the path. |
| `python -m plane_toolchain.config` | The toolchain | The local enable switch. It takes one argument: `apply`, `revert`, `enable` or `disable`. |
| `python -m plane_toolchain.raw_recount` | The toolchain | An offline count of `raw` tool calls in Claude Code and Codex transcripts. See [cli.md](cli.md#recounting-hosted-raw-usage-from-transcripts). |
| `python -m plane_toolchain.github_evidence_cli` | The toolchain | The GitHub PR gate and evidence driver. It takes one argument: `gate`, `evidence` or `commits`. See [GitHub Actions](github-actions.md). |
| `scripts/install_project.py` | This repository and the release archives | The installer. See [installer commands](#installer-commands). |
| `apply.sh` and `update.sh` | The `plane-mcp-cloud-v<version>` and `plane-mcp-selfhosted-v<version>` release archives | Wrappers around `scripts/install_project.py`. `sh apply.sh /path/to/project` runs `apply` for the archive's platform and `sh update.sh /path/to/project` runs `update`. Both stop with one line when `python3` is older than 3.11. The `plane-mcp-stdio-v<version>` archive carries neither. |
| `scripts/build-release-archives.sh OUTPUT_DIRECTORY` | This repository | Builds the three release archives from the committed files of the checked-out revision. It refuses an archive that lists an env or key file. |
| `scripts/release-tag-commit.sh OWNER/REPO TAG` | This repository | Prints the commit that a tag names, following an annotated tag. The release workflow runs it before and after it publishes. |
| `scripts/git-land-pr.sh` | This repository | Lands a branch through a pull request. Run it as `mise run git:land-pr`. |
| `scripts/github_examples.py` | This repository | `apply` or `revert` the example GitHub Actions workflows in a checkout, with an optional `--force`. |
| `scripts/github_plane_config.py` | This repository | `apply`, `revert` or `check` the Plane variables and secret on a GitHub repository. |
| `examples/github/plane_event.py` | This repository | A small Actions example that reads one task and, for the `comment` and `complete` actions, writes verified evidence. Run it as `mise run plane:example`. |

### mise tasks

`mise.toml` defines these tasks. Run one with `mise run <task>`, and pass arguments after `--`.

| Task | Command it runs |
| --- | --- |
| `setup` | `uv sync --locked` |
| `lint` | `ruff check` and `ruff format --check` |
| `lint:ci` | `actionlint`, `zizmor` and `shellcheck` over the workflows, examples and shell scripts, and `zsh -n` on the prompt script |
| `test` | The full test suite in parallel with coverage |
| `test:partial` | The test suite in parallel without coverage |
| `test:oldest` | The test suite in parallel on Python 3.12, the oldest supported version, in `.venv-oldest` |
| `check` | `lint`, `lint:ci`, then the tests that `scripts/select-checks.py` picks for the changed paths |
| `check:full` | `lint`, `lint:ci` and the full `test` task |
| `git:land-pr` | `scripts/git-land-pr.sh` |
| `plane:cli` | `python -m plane_toolchain.cli` |
| `plane:measure` | `python -m plane_toolchain.cli measure`. See [the measure command](measure.md) |
| `plane:recount` | `python -m plane_toolchain.raw_recount` |
| `plane:enable` and `plane:disable` | `python -m plane_toolchain.config enable` and `disable` |
| `plane:status` | `python3 src/plane_toolchain/session.py status` |
| `plane:example` | `python examples/github/plane_event.py` |
| `owner:plane:apply` and `owner:plane:revert` | `python -m plane_toolchain.config apply` and `revert` |
| `owner:project:apply`, `owner:project:update`, `owner:project:label` and `owner:project:revert` | `scripts/install_project.py` with the operation of the same name |
| `owner:github-examples:apply` and `owner:github-examples:revert` | `scripts/github_examples.py apply` and `revert` |
| `owner:github-config:apply`, `owner:github-config:revert` and `owner:github-config:check` | `scripts/github_plane_config.py apply`, `revert` and `check` |

## Launcher modes

The launcher is `.plane/plane.sh MODE` in an installed project and `templates/project/plane.sh MODE` in this repository. It finds its helpers in `lib/` beside itself and stops with exit code 1 if one is missing. It then locates the toolchain and, for most modes, hands over to Python. [The launcher and its helpers](project-install.md#the-launcher-and-its-helpers) explains the lookup.

| Mode | What it does |
| --- | --- |
| `mcp` | Starts the facade. It reads the project from `config/local.env` when `PLANE_PROJECT` is not exported, exports it, finds `PLANE_API_KEY` and runs `python -m plane_toolchain.facade`. |
| `cli ARGS` | Finds `PLANE_API_KEY` and runs `python -m plane_toolchain.cli ARGS`. |
| `session` | Prints the SessionStart hook JSON with the one-line switch status. It reports problems and exits 0, so a hook never blocks the client. |
| `status` | Prints `enabled`, `disabled` or `invalid`, the state of the checkout switch. It does not contact Plane. |
| `prompt` | Prints a `source` line for zsh that loads `scripts/plane-prompt.zsh` for a shell prompt hook. |
| `enable` and `disable` | Run `python -m plane_toolchain.config enable` or `disable` in the toolchain. |
| `doctor` and `doctor --fix` | Run the installer's `doctor` operation on the project. `--fix` applies repairs that lose nothing. |
| `skills install`, `skills install --force`, `skills uninstall` and `skills update` | Run the installer's `skills-install`, `skills-uninstall` and `skills-update` operations on the project. |

Any other first word, or a malformed `doctor` or `skills` call, prints a usage line to standard error and exits 2.

The `mcp` and `cli` modes need Python 3.11 or newer as `python3` on the path. They skip the key lookup while the switch reads `disabled`. [How the launcher finds the key](project-install.md#how-the-launcher-finds-the-key) gives the order they search in. The launcher removes `VIRTUAL_ENV`, `SOPS_AGE_KEY` and `SOPS_AGE_KEY_FILE` before it starts the toolchain.

## Installer commands

`scripts/install_project.py OPERATION TARGET [flags]` takes an operation and the target project checkout. Run it with `python3`, version 3.11 or newer.

| Operation | What it does |
| --- | --- |
| `apply` | Installs the integration into the target project and records what it changed in a receipt at `.plane/install.json`. It then offers to save the API key (only when standard input is a terminal) and installs the example GitHub Actions workflows as a best-effort step. |
| `update` | Brings an intact installation up to the current files and deploys the toolchain into the user data directory. It replaces files that equal an earlier installer version, adds files the current installer adds and names anything you edited without touching it. |
| `revert` | Removes what `apply` installed, as the receipt lists it, and the example workflows. Ignored local files such as values and the encrypted key stay for you to delete. |
| `label` | Makes sure the `awaiting-decision` label exists in the target's Plane project. It contacts Plane and needs `PLANE_API_KEY` in the environment. |
| `doctor` | Reports conflicting Plane configuration. It exits 1 while a problem remains, otherwise 0. |
| `skills-install`, `skills-uninstall` and `skills-update` | Install, remove or refresh the platform skill of an intact installation. |

| Flag | Applies to | Meaning |
| --- | --- | --- |
| `--platform {cloud,selfhosted}` | `apply` | The target platform. The default is `cloud`. |
| `--url URL` | `apply` | The hosted MCP endpoint written to `config/local.env`. |
| `--workspace WORKSPACE` | `apply` | The workspace slug written to `config/local.env`. |
| `--project PROJECT` | `apply` | The project UUID written to `config/local.env`. |
| `--no-preapprove` | `apply` | Does not add `plane` to `enabledMcpjsonServers` in `.claude/settings.json`. |
| `--no-key-prompt` | `apply` | Never asks for the Plane API key. |
| `--replace-toolchain` | `apply`, `update` | Replaces a deployed toolchain copy whose content differs. |
| `--fix` | `doctor` | Applies the repairs inside the project that lose nothing. |
| `--force` | `apply`, `skills-install` | Overwrites a pre-existing, unrecorded file (a skill copy or an example workflow) instead of leaving it. `revert` restores the earlier content. |

The parser accepts every flag with every operation and does not reject one that does not apply. [Installing into other projects](project-install.md) explains each operation.

## Exit codes

### CLI

| Code | Meaning |
| --- | --- |
| 0 | Success. |
| 2 | Usage error, including an argument the parser rejects, a missing `--destructive`, a gated verb while the owner's switch is off, and an object that is not found. |
| 3 | Configuration error: Plane disabled, an invalid `PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE` or `PLANE_PROJECT`, or a missing or invalid `PLANE_API_KEY`. |
| 4 | MCP, tool or transport failure, including a missing server tool, an HTTP 403 or other refusal, a rate limit and an unconfirmed delete. |
| 5 | A write that the response or a readback did not confirm, or a multi-step write that stopped part way. The write may still have happened. |
| 6 | The task or Page changed since your snapshot or read. |
| 130 | Interrupted. |

### Facade

| Code | Meaning |
| --- | --- |
| 0 | The server ran and stopped, or `--check-contract` found no drift. |
| 1 | The enabled facade could not start because settings are missing or invalid, or `--check-contract` found a missing tool, action or argument. |

Facade tool calls report failures as MCP tool errors and never as exit codes.

### Launcher

| Code | Meaning |
| --- | --- |
| 0 | Success, and always for `session`. |
| 1 | A helper or `session.py` is missing, Python is older than 3.11, the status check or project lookup failed, `PLANE_API_KEY` was not found, or the toolchain was not found. |
| 2 | Usage error. |

The `mcp`, `cli`, `enable`, `disable`, `doctor` and `skills` modes replace the launcher with the program they start, so that program's exit code is the result.

### Installer, switch and GitHub driver

| Program | Code | Meaning |
| --- | --- | --- |
| `scripts/install_project.py` | 0 | Success, or `doctor` found no problem. |
| `scripts/install_project.py` | 1 | An error, printed as one line, or `doctor` found a problem. |
| `scripts/install_project.py` | 2 | A usage error from the parser. |
| `python -m plane_toolchain.config` | 1 | A usage error or a failure, printed as one line. |
| `python -m plane_toolchain.github_evidence_cli` | 0 | The mode ran, or it was skipped on purpose, for example because `PLANE_API_KEY` is empty. |
| `python -m plane_toolchain.github_evidence_cli` | 1 | The gate or the evidence step failed or could not run. |
| `python -m plane_toolchain.github_evidence_cli` | 2 | The mode argument is not `gate`, `evidence` or `commits`. |
| `scripts/git-land-pr.sh` | 64 | A usage error. Other failures exit 1. |

## Environment variables

Exported values win over files. [Configuration](configuration.md#connection-values) explains where each value belongs and how the files layer.

### Plane connection and toolchain

| Variable | Default | Read by |
| --- | --- | --- |
| `PLANE_ENABLED` | `false` from the local switch | The facade, the CLI and the session reader. `true` permits remote access. Any value other than `true` or `false` stops the CLI with `Invalid PLANE_ENABLED` and shows as `invalid` in `status`. |
| `PLANE_MCP_URL` | `https://mcp.plane.so/http/api-key/mcp` | The facade and the CLI. The facade accepts only that endpoint, or a `localhost`, `127.0.0.1` or `::1` address. |
| `PLANE_WORKSPACE` | None | The facade and the CLI. The workspace slug: letters, digits, hyphens and underscores only. |
| `PLANE_PROJECT` | None | The facade and the CLI. The default project UUID. The facade needs it in its own environment, and the launcher exports it. |
| `PLANE_API_KEY` | None | The facade, the CLI, the installer's `label` step and the GitHub driver. Environment only, never a file value or an argument. |
| `PLANE_RATE_BUDGET` | `45` | The facade and the CLI. A whole number from 1 to 60, in requests per minute. Any other value keeps the default. See [the rate budget](facade.md#the-rate-budget). |
| `PLANE_MCP_PACING_SECONDS` | `1.0` | The connection. A test hook that can only shorten the pause between tool starts, to a value from 0 to 1. Any other value keeps the default. |
| `PLANE_TOOLCHAIN` | Found by the launcher | The launcher. The toolchain checkout to run. The launcher also reads it from `config/local.env`, and this repository's `mise.toml` sets it to the checkout root. See [Toolchain location](project-install.md#toolchain-location). |
| `PLANE_CONFIG_ROOT` | Set by the launcher | The facade, the CLI and the session reader. The project's checkout. Set it yourself only when you start the toolchain without the launcher. |
| `PLANE_AGENT_CONFIG_WRITES` | Off | The owner's switch. It is read from `config/local.env` only, never from the environment. |

### Search paths and key handling

| Variable | Default | Read by |
| --- | --- | --- |
| `XDG_CONFIG_HOME` | `~/.config` | The launcher and the installer, for the user-level `plane-toolchain/plane.enc.env` and the sops age key file. |
| `XDG_DATA_HOME` | `~/.local/share` | The launcher and the installer, for the deployed toolchain. |
| `XDG_CACHE_HOME` | `~/.cache` | The rate budget, for its shared state file. |
| `SOPS_AGE_KEY` and `SOPS_AGE_KEY_FILE` | The default sops age key file | The launcher and the installer, to decrypt `config/plane.enc.env`. The launcher removes both before it starts the toolchain. |
| `CLAUDE_CONFIG_DIR` and `CODEX_HOME` | `~/.claude` and `~/.codex` | The installer's `doctor`, to find user-level client configuration. |

### Measurement

| Variable | Default | Read by |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | None | `measure --write`. With it, token counts come from Anthropic's counting endpoint. Without it, the report estimates bytes divided by four. |
| `ANTHROPIC_COUNT_MODEL` | `claude-sonnet-5-5` | `measure --write`, unless `--count-model` is given. |

### GitHub driver and example

The GitHub variables are set by the composite actions and example workflows. [GitHub Actions](github-actions.md) explains them.

| Variable | Default | Read by |
| --- | --- | --- |
| `GH_TOKEN` | None | The GitHub driver. The token for GitHub API calls. |
| `GITHUB_API_URL` | `https://api.github.com` | The driver. It must be HTTPS on `api.github.com` or the host in `PLANE_GITHUB_ENTERPRISE_HOST`. |
| `GITHUB_SERVER_URL` | `https://github.com` | The driver. |
| `GITHUB_REPOSITORY`, `GITHUB_EVENT_NAME`, `GITHUB_EVENT_PATH`, `GITHUB_REF`, `GITHUB_SHA`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT` and `GITHUB_STEP_SUMMARY` | Set by GitHub | The driver, and for some the example. |
| `PLANE_GITHUB_ENTERPRISE_HOST` | None | The driver. An extra allowed GitHub API host. |
| `PLANE_COMMENT_SOURCE` | None | The driver. Must not be empty. |
| `PLANE_EVIDENCE_LABEL` | None | The `evidence` mode. Must not be empty. |
| `PLANE_EVIDENCE_CONCLUSION` | None | The `evidence` mode: `success`, `failure` or `cancelled`. Set this or `PLANE_EVIDENCE_NEEDS`, not both. |
| `PLANE_EVIDENCE_NEEDS` | None | The `evidence` mode. The JSON of the workflow's `needs`. |
| `PLANE_REFERENCES_FIELD` | `Plane-Tasks` | The driver. The commit or pull request field that names tasks. |
| `PLANE_REFERENCES_PATTERN` | `[A-Z][A-Z0-9]*-\d+[A-Z]?` | The driver. The task reference pattern. |
| `PLANE_REFERENCES_MIN` and `PLANE_REFERENCES_MAX` | `1` and `3` | The driver. The allowed number of references. |
| `PLANE_MAINTENANCE_FIELD`, `PLANE_MAINTENANCE_AUTHOR`, `PLANE_MAINTENANCE_TITLE_PREFIX`, `PLANE_MAINTENANCE_BRANCH_PREFIX`, `PLANE_MAINTENANCE_BASE` and `PLANE_MAINTENANCE_ALLOWED_FILES` | Empty, which turns the exemption off | The driver. The opt-in exemption for bounded dependency pull requests. |
| `PLANE_MAINTENANCE_VALUE` | `dependency-update` | The driver. |
| `PLANE_EXAMPLE_ACTION` | `check` | `examples/github/plane_event.py`: `check`, `comment` or `complete`. |
| `PLANE_WORKITEM_ID`, `PLANE_DEFAULT_BRANCH`, `PLANE_DEPLOYMENT_VERIFIED` and `PLANE_DONE_STATE_ID` | None | The example, for the `comment` and `complete` actions. |
| `PLANE_TOOLCHAIN_REF` | None | The example workflows. A GitHub Actions repository variable holding the full 40-character commit SHA of the toolchain to check out. |

### Landing pull requests

`scripts/git-land-pr.sh`, which `mise run git:land-pr` runs, reads these variables. It also sets `GH_PROMPT_DISABLED` for the `gh` commands it starts.

| Variable | Default | Meaning |
| --- | --- | --- |
| `GIT_LAND_PR_ATTEMPTS` | `3` | How many times the script merges `origin/main` again and repeats the wait when main moved while the workflow ran. |
| `GIT_LAND_PR_GATES` | Empty | A space-separated list of mise tasks to run in the branch's worktree before the push. The `--gates` and `--no-gates` options override it. |
| `GIT_LAND_PR_POLL` | `10` | Seconds between checks of the workflow run. |
| `GIT_LAND_PR_TIMEOUT` | `900` | Seconds to wait for the workflow run before giving up. |
| `GIT_LAND_PR_WORKFLOW` | `ci.yml` | The workflow whose run the script waits for. |

## Facade tools

The facade has eight tools. Each takes `action` and an `arguments` object, and each has a `help` action that returns the arguments and rules for one action or for all of them. [Facade tools](facade.md#tools-and-actions) describes the arguments.

| Tool | Actions |
| --- | --- |
| `task` | `show`, `list`, `count`, `search`, `projects`, `states`, `labels`, `state_show`, `label_show`, `label_tasks`, `members`, `types`, `history`, `pql`, `me`, `create`, `update`, `repair`, `archive`, `unarchive`, `archived`, `delete`, `start`, `pause`, `block`, `unblock`, `finish`, `state_create`, `state_update`, `state_delete`, `label_create`, `label_update`, `label_delete` |
| `page` | `list`, `show`, `create`, `patch`, `link`, `attached`, `archive`, `delete`, `unlink` |
| `comment` | `list`, `show`, `add`, `update`, `delete` |
| `relation` | `list`, `add`, `delete`, `plan` |
| `project` | `list`, `show`, `features`, `members`, `create`, `update`, `archive`, `unarchive`, `worklog_summary`, `update_features` |
| `module` | `list`, `show`, `tasks`, `create`, `update`, `add`, `remove`, `archive`, `unarchive`, `delete` |
| `intake` | `list`, `show`, `add`, `accept`, `decline`, `snooze`, `duplicate`, `delete` |
| `raw` | One hosted action that has no verb: `tool`, `action` and `arguments`, with optional `project`, `destructive` and `full` |

## Related

- [CLI reference](cli.md)
- [Configuration](configuration.md)
- [Installing into other projects](project-install.md)
- [GitHub Actions](github-actions.md)
