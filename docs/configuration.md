# Configuration and client integration

Plane Toolchain reads its configuration from a few git-ignored files and from the environment. This guide covers where those files live, every environment variable the toolchain reads, how the API key is supplied, the enable switch, the owner's switch for agent writes, the hosted rate budget and the client registration files. For installing into a project, see [project install](project-install.md). For symptoms and fixes, see [troubleshooting](troubleshooting.md).

All configuration applies to the checkout or project it sits in. The toolchain changes no global Codex, Claude or shell files.

## Config file locations

The paths depend on where the toolchain runs.

| Context | Non-secret values | Optional encrypted key (for `sops exec-env`) |
| --- | --- | --- |
| This repository's checkout | `config/local.env` (also `config/defaults.env` and `.env`) | `config/plane.enc.env` |
| A project installed with `scripts/install_project.py` (has `.plane/plane.sh`) | `config/local.env` only (`.plane/local.env` until moved) | `config/plane.enc.env` (`.plane/plane.enc.env` until moved) |

Later files win. In this repository the order is `config/defaults.env`, `.env`, then `config/local.env`. `config/defaults.env` is tracked and holds only `PLANE_ENABLED=false`. An installed project reads only its own `local.env`, never the project's `.env` or other `config/` files.

In a linked worktree of either, the main checkout's git-ignored file is the fallback, found through the git common directory. The worktree's own `local.env` overrides the main one per key. Writes such as `plane:enable` always target the current checkout's `config/local.env`.

`.deploy/env` is a legacy fallback that is read only when `config/local.env` is absent. It is read in place of `config/local.env`, with no main-checkout fallback. `plane:enable` and `plane:disable` refuse to create `config/local.env` beside a legacy `.deploy/env`. Migrate it to `config/local.env` first.

The reader treats every `local.env` as literal text and never runs it as shell. A line is `NAME=value`, optionally written as `export NAME=value`. The reader drops a trailing ` # comment` and removes one matching pair of quotes. A line in any other form, for example `PLANE_PROJECT = value`, is not read. Keep these values in git-ignored files. The reader ignores `PLANE_MCP_URL` when it comes from `config/defaults.env` or from any file that git tracks or that is a symlink, because the API key is sent to that address.

## Connection values

Exported values win over every file. The table lists what the toolchain reads from the environment or from `local.env`.

| Variable | Purpose |
| --- | --- |
| `PLANE_ENABLED` | The literal `true` permits remote access. Any other value, or no value, leaves it disabled. A value other than `true` or `false` makes the CLI stop with `Invalid PLANE_ENABLED` and reports as `invalid` in `status` |
| `PLANE_MCP_URL` | Optional. The HTTPS endpoint for API-key callers. The default is `https://mcp.plane.so/http/api-key/mcp` |
| `PLANE_WORKSPACE` | The workspace slug. Letters, digits, hyphens and underscores only |
| `PLANE_PROJECT` | The project UUID. Resolve it with the `project` tool of the hosted MCP server |
| `PLANE_API_KEY` | The Plane Cloud API key of a user with access to the project. Read from the environment only, never from a file or an argument |
| `PLANE_RATE_BUDGET` | Optional. The number of hosted requests the toolchain sends in any one minute, from 1 to 60. The default is 45. Plane Cloud refuses more than 60 a minute for each key, so the default leaves room for other clients. Any other value keeps the default. See [the rate budget](cli.md#the-rate-budget) |
| `PLANE_MCP_PACING_SECONDS` | For tests. The toolchain waits one second between hosted tool starts. This variable can only shorten the wait, to a value from 0 to 1. The stdio tests use it so that they do not wait out the real spacing. No launcher or configuration file sets it, and any other value keeps the one-second default |
| `PLANE_TOOLCHAIN` | The directory of the toolchain the launcher runs. Read by the launcher, not by Python. See [Toolchain location](project-install.md#toolchain-location). `mise.toml` sets it to the checkout root for this repository |
| `PLANE_CONFIG_ROOT` | The project whose `local.env` the session reader and the facade read. The launcher sets it. Set it yourself only when you start the toolchain without the launcher |
| `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` | Where deployed toolchains, the shared encrypted key and the rate budget's state file live. Each falls back to its usual `$HOME` default |
| `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE` | The age key that `sops` uses to decrypt `plane.enc.env`. The launcher removes both from the environment before it starts the toolchain |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_COUNT_MODEL` | Used only by the `measure` command for exact token counts. Without the key it reports an estimate. See [benchmark method](benchmark-method.md) |

The GitHub Actions evidence scripts read further `PLANE_` variables, such as `PLANE_EVIDENCE_CONCLUSION` and `PLANE_REFERENCES_MIN`. Those belong to the workflows, not to your local configuration. They are described in [GitHub Actions](github-actions.md).

### The endpoint

Point `PLANE_MCP_URL` at the hosted MCP endpoint. The Plane web address is the wrong URL. HTTP is allowed only for loopback development. The URL may not carry credentials, a query or a fragment. The client never follows a redirect, because every request carries the API key. A 3xx answer fails the call with `Plane MCP endpoint answered with a redirect; check PLANE_MCP_URL`, so the key never goes to another address.

The CLI and the facade apply different endpoint policies on purpose. The CLI accepts any HTTPS `PLANE_MCP_URL` that comes from the environment or from the untracked `config/local.env`, because you run it yourself and chose that value, for example to reach a proxied endpoint. The facade accepts only the Plane Cloud endpoint, where an unset value means the same, or a loopback address such as `http://127.0.0.1:PORT/mcp` for development and tests. It refuses every other URL with `Facade requires the hosted Plane API-key endpoint`. An agent client starts the facade and controls part of its environment, so the facade refuses to let that environment send the API key to an arbitrary host. Both entry points share the same URL validation in `Settings`, which requires HTTPS outside loopback and refuses credentials, queries and fragments.

### PLANE_PROJECT and the facade

The CLI reads `PLANE_PROJECT` from the environment, from the file layers above or from `--project`. The facade is stricter. When the enable switch is on, the facade requires `PLANE_PROJECT` in its own process environment, and a value that appears only in a `local.env` file does not count. Without it the facade refuses to start with `PLANE_PROJECT must be set in the facade's environment`. The same refusal applies to a request made after the variable has gone.

You rarely meet this rule, because the launcher, `plane.sh mcp`, exports `PLANE_PROJECT` from `config/local.env` when it is not already exported. A launcher from v0.15.0 or earlier exports only `PLANE_CONFIG_ROOT`, and the facade then reads the value from the `config/local.env` of that project. A facade started with neither variable, for example by running `python -m plane_toolchain.facade` yourself, still refuses to start. A disabled facade starts without a project. See [starting the facade directly](facade.md#starting-the-facade-directly).

`mise.toml` does not declare `PLANE_PROJECT` as a required variable. Its `[env]` section sets only `UV_PYTHON` and `PLANE_TOOLCHAIN`, so a `mise` task or `mise exec` never fails on a missing `PLANE_PROJECT` before the toolchain starts. The check happens in the facade and the CLI, with the messages above and in [troubleshooting](troubleshooting.md).

## The API key

`PLANE_API_KEY` is read from the environment only. The launcher puts it there for the facade and the CLI. It uses the key from its own environment if one is set. Otherwise it decrypts the key with sops from the first of these files that holds it: `config/plane.enc.env`, `.plane/plane.enc.env`, the main checkout's same two paths in a linked worktree, and `${XDG_CONFIG_HOME:-$HOME/.config}/plane-toolchain/plane.enc.env`. The age key is `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE` or the default sops age keys file, `${XDG_CONFIG_HOME:-$HOME/.config}/sops/age/keys.txt` or `$HOME/Library/Application Support/sops/age/keys.txt`. With nothing found, the launcher stops and names `PLANE_API_KEY` and the paths it tried. The lookup lives in the `key.sh` helper, which never prints or writes the key. [Decision 0010](decisions/0010-launcher-is-a-dispatcher-with-sourced-helpers.md) records the rule for what the launcher and its helpers may contain.

In this repository, keep the key in `config/plane.enc.env`. In a linked worktree the launcher finds the main checkout's copy, so you never need to start Claude or Codex inside `sops exec-env`.

The CLI run through `mise run plane:cli` does not decrypt anything. To use an encrypted key with it, inject the key for one command:

```sh
sops exec-env config/plane.enc.env 'mise run plane:cli -- task list'
```

Through the launcher, `bash .plane/plane.sh cli task list` finds the key itself. Keep the encrypted environment's endpoint on `https://mcp.plane.so/http/api-key/mcp`.

## Enable and disable

```sh
mise run plane:enable
mise run plane:status
mise run plane:disable
```

In an installed project, use `bash .plane/plane.sh enable`, `status` and `disable`. These commands change only `PLANE_ENABLED` in the ignored `config/local.env` and keep unrelated values. `owner:plane:apply` remembers the first baseline, and `owner:plane:revert` restores it. An explicit disable always disables the local switch. An exported `PLANE_ENABLED` takes precedence over the file, so clear that override when you use the local controls.

`status` reads literal values without running shell text. It reports `enabled`, `disabled` or `invalid`, does not test credentials and does not contact Plane. Every request checks the switch. Disabling a running facade closes its hosted connection and returns `Plane integration disabled`.

## The owner's switch for agent writes

`PLANE_AGENT_CONFIG_WRITES` is a project value that only the owner sets. It is not a connection value, and the toolchain never reads it from the environment. Add the line `PLANE_AGENT_CONFIG_WRITES=true` to the git-ignored `config/local.env` to let agents make the changes it guards. Remove the line, or set any other value, to stop them.

The switch guards these verbs:

- The Intake verbs `intake accept`, `intake decline`, `intake snooze`, `intake duplicate` and `intake delete`.
- The project verbs `project create`, `project update`, `project unarchive` and `project update_features`. `project archive` is not behind the switch but needs `destructive`.
- The module verb `module unarchive`, which puts an archived module back among the open modules. `task unarchive` is not behind the switch.
- The verbs that create, update and delete the project's states and labels: `task state_create`, `task state_update`, `task state_delete`, `task label_create`, `task label_update` and `task label_delete`.

The CLI and the facade read the value from `config/local.env` only (`.plane/local.env` in an installed project that has not moved it yet), with the same worktree and main-checkout layering as the other values, and a later line wins. An exported variable of the same name, a tool argument, `config/defaults.env` and `.env` are all ignored, because the agent that the switch holds back could set any of them. A missing, unreadable or different value means the switch is off, and a guarded verb is then refused before any request reaches Plane. Keep the file out of the agent's write permissions where you can, because a file the agent may edit is a switch the agent may turn on.

## Codex, Claude and Antigravity

`.mcp.json`, `.codex/config.toml` and `.agents/plugins/plane/mcp_config.json` start the project-local stdio facade. Each runs `templates/project/plane.sh mcp` through `mise exec`, and `mise.toml` sets `PLANE_TOOLCHAIN` to the checkout root so that the entry finds the script from any subdirectory, from a linked worktree or from the extracted stdio release. This is the launcher that installed projects use, run in place. It sources the helpers in `templates/project/lib/`, which an installed project keeps in `.plane/lib/` (see [The launcher and its helpers](project-install.md#the-launcher-and-its-helpers)). Run the client from this checkout or a directory beneath it so that mise finds the project's tools.

Inside a toolchain checkout the launcher treats the checkout as both the project and the toolchain, so this checkout needs no `PLANE_TOOLCHAIN` setting of its own. The facade reads the checkout's local configuration and honours its enable switch on every call. Its eight tools share the CLI's verb core and call the hosted API-key endpoint of Plane Cloud. [ADR 0007](decisions/0007-local-mcp-facade.md) records this authentication boundary.

Consumer projects installed by `scripts/install_project.py` start the facade with `bash .plane/plane.sh mcp`, and the registration lives in `.mcp.json`, `.codex/config.toml`, `.grok/config.toml` and `.agents/mcp_config.json`. See [Supported clients](project-install.md#supported-clients).

The Codex entry forwards `PLANE_API_KEY`, `PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE`, `PLANE_PROJECT`, `PLANE_TOOLCHAIN`, `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE` and `XDG_CONFIG_HOME` through `env_vars`. Claude's stdio child inherits the environment of the process that launched it. The facade itself reads the key only from its environment, where the launcher puts it. Codex and Claude also run a SessionStart hook that calls the same offline status reporter. Restart a session to load new MCP configuration or hooks. A user-level Plane connector can coexist with the project's registration, although `doctor` warns about it in an installed project.

### Checking the hosted contract

Run the read-only hosted contract check before you use a new upstream tool version.

```sh
mise exec -- uv run --locked python -m plane_toolchain.facade --check-contract
```

The check compares the tool, action and argument names the verb core uses with the hosted `tools/list` response, using each action's own argument list from the tool description. It exits non-zero on a missing contract. The facade also runs the check once per session at start-up and logs a warning to standard error when it finds drift, without failing any request. See [facade tools](facade.md) for arguments, connection recovery and the registration rollback.

## Shell prompt

With mise activated in zsh, entering this project installs `[Plane:enabled]`, `[Plane:disabled]` or `[Plane:invalid]` in the prompt. The badge refreshes before each prompt, but the status comes from a cache. Python runs again only when `PLANE_ENABLED`, `config/defaults.env`, `.env`, `config/local.env`, `.deploy/env` or `.plane/local.env` changed (modification time or size), or after 30 seconds. Without the zsh `zstat` and `datetime` modules it runs on every prompt. Leaving the project removes the badge and restores the previous prompt. Bash, fish and non-interactive shells can use `mise run plane:status` and get no badge.

## Blocked tasks

An agent that is blocked on a human decision posts a comment with the exact question and options, adds the project label `awaiting-decision` and moves the task out of In Progress unless other work on it continues. It confirms both writes from the response when it returns the stored object, and otherwise with one read. `task block` in the [Plane CLI](cli.md) does all of this in one command, and `task unblock` removes the label. The label means that the agent is blocked until a human answers the question in the latest comment. The agent removes the label once the answer arrives and then resumes the task.

## Local project data

Keep real endpoints and resource identities in ignored local configuration or your secret manager. The public repository contains no deployment destinations, real task IDs or credentials. Plane holds planning and task scope, and the public code targets Plane Cloud.
