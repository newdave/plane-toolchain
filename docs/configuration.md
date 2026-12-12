# Configuration and client integration

All configuration applies to this checkout. No global Codex, Claude or shell files are changed.

## Config file locations

The paths depend on where the toolchain runs.

| Context | Non-secret values | Optional encrypted key (for `sops exec-env`) |
| --- | --- | --- |
| This repository's checkout | `config/local.env` (also `config/defaults.env`, `.env`) | `config/plane.enc.env` |
| A project installed with `scripts/install_project.py` (has `.plane/plane.sh`) | `config/local.env` only (`.plane/local.env` until moved) | `config/plane.enc.env` (`.plane/plane.enc.env` until moved) |

In a linked worktree of either, the main checkout's git-ignored file is the fallback, found through the git common dir. The worktree's own `local.env` overrides the main one per key.

`.deploy/env` is a legacy fallback, used only when `config/local.env` is absent; it is read in place of `config/local.env`, with no main-checkout fallback. `plane:enable` and `plane:disable` refuse to create `config/local.env` beside a legacy `.deploy/env`: migrate it to `config/local.env` first.

## Connection values

Inject these values into the process environment using your secret manager or CI settings:

| Variable | Purpose |
| --- | --- |
| `PLANE_ENABLED` | Literal `true` to permit remote access; default is disabled |
| `PLANE_MCP_URL` | Optional. HTTPS streamable HTTP endpoint for API-key callers; default `https://mcp.plane.so/http/api-key/mcp` |
| `PLANE_WORKSPACE` | Existing workspace slug |
| `PLANE_PROJECT` | Project UUID; resolve it with the authenticated MCP project tool |
| `PLANE_MCP_PACING_SECONDS` | Test-only. The toolchain waits one second between hosted tool starts. This variable can only shorten that wait, to a value between 0 and 1, and the stdio tests use it so they do not wait out the real spacing. No launcher or configuration file sets it, and any other value keeps the one-second default |
| `PLANE_RATE_BUDGET` | Optional. The number of hosted requests the toolchain sends in any one minute, from 1 to 60; default 45. Plane Cloud refuses more than 60 a minute for each key, so the default leaves room for other clients. Any other value keeps the default. See [the rate budget](cli.md#the-rate-budget) |
| `PLANE_API_KEY` | Secret Plane Cloud API key for a user with the required project access. Read from the environment only |

The client needs the hosted MCP endpoint, not the Plane web URL. HTTP is allowed only for loopback development. Keys are never accepted in URL query strings or command arguments. The client never follows a redirect: every request carries the API key, so a 3xx answer from the endpoint fails the call with "Plane MCP endpoint answered with a redirect; check PLANE_MCP_URL" instead of sending the key to another address.

The CLI and the facade apply different endpoint policies, on purpose. The CLI accepts any HTTPS `PLANE_MCP_URL` that comes from the environment or from the untracked `config/local.env`, because you run it yourself and chose that value, for example to reach a self-hosted or proxied endpoint. The facade accepts only the Plane Cloud endpoint, `https://mcp.plane.so/http/api-key/mcp` (an unset value means the same), or a loopback address such as `http://127.0.0.1:PORT/mcp` for development and tests, and it refuses every other URL with `Facade requires the hosted Plane API-key endpoint`. An agent client starts the facade and controls part of its environment, so the facade does not let that environment direct the API key to an arbitrary HTTPS host. Both entry points share the same URL validation in `Settings`, which still requires HTTPS outside loopback and refuses credentials, queries and fragments.

The CLI reads the non-secret values (`PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE`, `PLANE_PROJECT`) from ignored `config/local.env` as literal text; exported values take precedence. The MCP facade is stricter about the project: when it is enabled, it requires `PLANE_PROJECT` in its own environment. The launcher, `plane.sh mcp`, exports the value from `config/local.env` when it is not already exported, so a project that keeps the value in that file needs no further change. A launcher from an earlier release does not export it, so the facade reads it from the `config/local.env` of the checkout named by `PLANE_CONFIG_ROOT` in that case. See [starting the facade directly](facade.md#starting-the-facade-directly). `PLANE_MCP_URL` is ignored when it comes from `config/defaults.env` or any file git tracks, because the API key is sent to it. `PLANE_API_KEY` is read from the environment only. To keep it in SOPS-encrypted `config/plane.enc.env`, inject it per command: `sops exec-env config/plane.enc.env 'mise run plane:cli -- task list'`.

### The owner's switch for agent writes

`PLANE_AGENT_CONFIG_WRITES` is a project value that only the owner sets. It is not in the table above because it is not a connection value and it is never read from the environment. Add the line `PLANE_AGENT_CONFIG_WRITES=true` to the git-ignored `config/local.env` to let agents make the changes it guards, and remove it, or set any other value, to stop them. It guards the Intake triage verbs `intake accept`, `intake decline`, `intake snooze` and `intake duplicate`, together with `intake delete`, and the six verbs that create, update and delete the project's states and labels, `task state_create`, `task state_update`, `task state_delete`, `task label_create`, `task label_update` and `task label_delete`. The CLI and the facade read the value from `config/local.env` only (`.plane/local.env` in an installed project that has not moved it yet), with the same worktree and main-checkout layering as the other values, and a later line wins. An exported variable of the same name, a tool argument, `config/defaults.env` and `.env` are ignored, because the agent that the switch holds back could set any of them. A missing, unreadable or different value means the switch is off, and a guarded verb is then refused before any request reaches Plane. Keep the file out of the agent's write permissions where you can, because a file the agent may edit is a switch the agent may turn on.

In a git worktree, the git-ignored `config/local.env` is not checked out. In a linked worktree, `config/local.env` is merged per key: the main checkout's values first (found through `git rev-parse --git-common-dir`), the worktree's own file overriding them. Writes such as `plane:enable` always target the current checkout's `config/local.env`.

## Enable and disable

```sh
mise run plane:enable
mise run plane:status
mise run plane:disable
```

These tasks change only `PLANE_ENABLED` in ignored `config/local.env`. They preserve unrelated values. `owner:plane:apply` remembers the first baseline; `owner:plane:revert` restores it. Explicit `plane:disable` always disables the local switch. An exported `PLANE_ENABLED` takes precedence over the file; clear that override when using local controls.

`plane:status` reads literal values without executing shell text. It reports enabled, disabled or invalid. It does not test credentials or contact Plane.

## Codex, Claude and Antigravity

`.mcp.json`, `.codex/config.toml` and `.agents/plugins/plane/mcp_config.json` start the project-local stdio facade by running `templates/project/plane.sh mcp` through `mise exec`. `mise.toml` sets `PLANE_TOOLCHAIN` to the checkout root, and the entry finds the script through it, so a client started in a subdirectory, in a linked worktree or in the extracted stdio release works too. That is the same launcher installed projects use, run in place; it sources the helpers that sit in `templates/project/lib/` beside it, which an installed project keeps in `.plane/lib/` (see [The launcher and its helpers](project-install.md#the-launcher-and-its-helpers)). When it runs from `templates/project/` inside a toolchain checkout, it treats that checkout as both the project and the toolchain, so this checkout needs no `PLANE_TOOLCHAIN` setting. Run the client from this checkout or a directory beneath it so mise finds the project's tools. The facade reads the checkout's existing local configuration and honours its enable switch for every call. Its six tools share the CLI's verb core and call Plane Cloud's hosted API-key endpoint. [ADR 0007](decisions/0007-local-mcp-facade.md) records this authentication boundary.

Consumer projects installed by `scripts/install_project.py` start the facade with `bash .plane/plane.sh mcp`. In both cases the launcher uses `PLANE_API_KEY` from the environment, or else decrypts it with sops from the first of `config/plane.enc.env`, `.plane/plane.enc.env`, the main checkout's same two paths (linked worktree) and `${XDG_CONFIG_HOME:-$HOME/.config}/plane-toolchain/plane.enc.env`. The age key is `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE` or the default sops age keys file (`${XDG_CONFIG_HOME:-$HOME/.config}/sops/age/keys.txt`, or `$HOME/Library/Application Support/sops/age/keys.txt`). With nothing found it stops and names `PLANE_API_KEY` and the paths tried. In this checkout, keep the key in `config/plane.enc.env`; in a linked worktree the launcher finds the main checkout's copy, so you never need to start Claude or Codex inside `sops exec-env`. The Codex entry forwards `PLANE_API_KEY`, the non-secret Plane overrides and the sops variables through `env_vars`. Claude's stdio child inherits the launching process environment. Keep the encrypted environment's endpoint on `https://mcp.plane.so/http/api-key/mcp`. The facade itself reads the key only from its environment, where the launcher puts it. The sops lookup lives in the `key.sh` helper, which never prints or writes the key. [Decision 0010](decisions/0010-launcher-is-a-dispatcher-with-sourced-helpers.md) records the rule for what the launcher and its helpers may contain.

The read-only hosted contract check runs before using a new upstream tool version.

```sh
mise exec -- uv run --locked python -m plane_toolchain.facade --check-contract
```

The check compares the tool, action and argument names the verb core uses with the hosted `tools/list` response, using each action's own argument list from the tool description, and exits non-zero on a missing contract. The facade also runs this check once per session at startup and logs a warning to standard error when it finds drift, without failing any request. See [facade tools](facade.md) for arguments, connection recovery and the registration rollback.

Codex and Claude have project SessionStart hooks calling the same offline status reporter. Restart a session to load MCP configuration or new hooks. `PLANE_ENABLED` is enforced by the facade and the CLI. A user-level Plane connector can coexist with this project's registration.

## Shell prompt

With mise activated in zsh, entering this project installs `[Plane:enabled]`, `[Plane:disabled]` or `[Plane:invalid]` in the prompt. The badge refreshes before each prompt, but the status comes from a cache: python3 runs again only when `PLANE_ENABLED`, `config/defaults.env`, `.env`, `config/local.env`, `.deploy/env` or `.plane/local.env` changed (modification time or size), or after 30 seconds. Without the zsh `zstat` and `datetime` modules it runs every prompt. Leaving the project removes it and restores the previous prompt. Bash, fish and non-interactive shells can use `mise run plane:status`; they do not get a prompt badge.

## Blocked tasks

An agent blocked on a human decision posts a comment with the exact question and options, adds the project label `awaiting-decision` and moves the task out of In Progress unless other work on it continues. It confirms both writes: from the response when it returns the stored object, otherwise by one read. `task block` in the [Plane CLI](cli.md) does all of this in one command, and `task unblock` removes the label. The label means the agent is blocked until a human answers the question in the latest comment. The agent removes it once the answer arrives and then resumes the task.

## Local project data

Keep real endpoints and resource identities in ignored local configuration or your secret manager. The public repository contains no deployment destinations, real task IDs or credentials. Plane holds planning and task scope; the public code targets Plane Cloud.
