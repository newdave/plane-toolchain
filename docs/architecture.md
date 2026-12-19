# Architecture

The toolchain is a local facade, a CLI, a launcher and Plane's hosted MCP server. This page covers each part, how a request travels through them, what crosses each boundary and how the facade process behaves while it runs. Read it before you decide to use the toolchain or before you change it. For setup, see [project-install.md](project-install.md). For the exact arguments of each verb, see [facade.md](facade.md) and [cli.md](cli.md).

## Components

Plane hosts an MCP server at `mcp.plane.so`. The project connects to that server and does not run it. The project runs one local stdio MCP server, the facade, plus a command-line interface (the CLI). Both are thin front ends over one shared verb core in Python, and the verb core is the only code that talks to Plane.

| Component | What it is |
| --- | --- |
| Hosted MCP server | Plane's own server, reached over Streamable HTTP with an API key. The project has no code on the server side. |
| Facade | A local stdio MCP server named `plane` with eight tools: `task`, `page`, `comment`, `relation`, `project`, `module`, `intake` and `raw`. Agent clients start it. |
| CLI | `python -m plane_toolchain.cli`, run as `mise run plane:cli -- <group> <action>` or through `plane.sh cli`. It is for people and scripts. |
| Verb core | `verbs.py` and the modules it calls. A verb is one action such as `task show`. The facade and the CLI call the same functions, so they behave the same way. |
| Launcher | `plane.sh`, a short bash dispatcher installed in the project's `.plane/` directory. |
| Clients | Claude Code, Codex, Grok Build and Antigravity start the facade through the launcher. GitHub Actions run the example workflows in `examples/github/`. |

```mermaid
flowchart LR
  agent[Agent client] -->|stdio MCP| launcher[plane.sh mcp]
  launcher --> facade[Facade]
  facade --> verbs[Shared verbs]
  terminal[Terminal or script] --> cli[CLI]
  cli --> verbs
  verbs -->|Streamable HTTP, API key| plane[(Plane Cloud hosted MCP server)]
```

## How a request flows

An agent calls a facade tool, for example `task` with the action `show`. The facade checks the arguments against the table in `verbs.py`, refuses a write that needs the owner's switch while the switch is off, and hands the operation to the connection owner. The connection owner opens the hosted connection if none is open, waits for the rate budget and calls the matching tool on the hosted MCP server. The verb core converts Markdown to the HTML Plane stores and back. After a write it reads the stored object to verify it, then returns a compact result.

The CLI takes the same route without the stdio layer: it parses a command line, calls the same verb and prints the result.

A call that fails after it was sent is not replayed blindly. For state, label, assignee and parent writes the core reads the field back and sends the write once more only when the change is missing, as [decision 0009](decisions/0009-settle-uncertain-writes-by-reading-back.md) describes. For other uncertain writes the caller gets a message that the outcome must be checked with a read.

## The launcher

Every client runs `plane.sh` before any Python code exists, so the launcher stays small. [Decision 0010](decisions/0010-launcher-is-a-dispatcher-with-sourced-helpers.md) limits it to four jobs: find the project and source its helpers, prepare the environment and check that `python3` is new enough, start Python, and print one-line errors. It contains no MCP or CLI logic and never decides whether Plane is enabled or which project is selected.

The helpers sit beside it in `.plane/lib/` and are installed with it. The launcher stops with a message if one is missing.

| Helper | Purpose |
| --- | --- |
| `localenv.sh` | Finds the project's ignored `local.env` files, refuses one that git tracks or that is a symlink, and reads `PLANE_TOOLCHAIN` as text without sourcing the file. |
| `release.sh` | Compares dotted versions and picks the newest extracted release archive. |
| `toolchain.sh` | Searches the usual deployment locations for the toolchain and refuses one that sits inside the project. |
| `key.sh` | Finds `PLANE_API_KEY` in the environment or, failing that, through sops. |

## Upstream connections

The facade and the CLI both open the same kind of connection to Plane. It is Streamable HTTP to `https://mcp.plane.so/http/api-key/mcp`, which is the default when `PLANE_MCP_URL` is unset. Each request carries two headers, `Authorization: Bearer <API key>` and `x-workspace-slug: <workspace>`, set in `connection.py`. The client does not follow redirects and refuses any redirect response, so the key never travels to a second host.

`Settings.from_env` in `settings.py` validates the URL for both entry points. It requires HTTPS, with plain HTTP allowed only for `localhost`, `127.0.0.1` and `::1`, and it refuses credentials, a query string or a fragment in the URL. The two entry points differ on purpose:

- The CLI accepts any URL that passes that validation, because you run it yourself and chose the value. This is how a self-hosted or proxied endpoint is reached.
- The facade accepts only the Plane Cloud endpoint or a loopback address, and refuses anything else with `Facade requires the hosted Plane API-key endpoint` (`verbs.py`). An agent client controls part of the facade's environment, and this rule stops that environment from sending the API key to an arbitrary host.

The hosted server has a second endpoint, `https://mcp.plane.so/http/mcp`, which uses OAuth. Clients that connect to Plane directly use it, as [decision 0006](decisions/0006-hard-cutover-to-plane-cloud-pro.md) set up and [decision 0007](decisions/0007-local-mcp-facade.md) replaced for this project. The facade and the CLI never use the OAuth endpoint.

For self-hosted Plane, the installer verifies the HTTPS entries you configured in `.mcp.json` and `.codex/config.toml` and leaves their authentication to you. See [project-install.md](project-install.md#selecting-self-hosted-plane). The facade does not connect to a self-hosted server.

## Downstream connections

Clients reach the facade over stdio, which needs no network and no authentication of its own. The API key stays in the facade's environment and is never part of a tool result. The launcher takes it from the environment or decrypts it with sops from `config/plane.enc.env`, and removes the age key variables before it starts Python.

GitHub Actions use a separate path. The example workflows in `examples/github/` run either `examples/github/plane_event.py` or `python -m plane_toolchain.github_evidence_cli`. Both open the same hosted API-key connection as the CLI, using `PLANE_API_KEY`. `github_evidence_cli.py` also reads pull request and commit data from the GitHub REST API at `https://api.github.com` with `Authorization: Bearer <GitHub token>`. It accepts a different `GITHUB_API_URL` only when the host is `api.github.com` or the host named by `PLANE_GITHUB_ENTERPRISE_HOST`, so the token goes nowhere else. See [github-actions.md](github-actions.md).

## Facade behaviour

The facade is one process per client session.

The enable switch is checked on every call. `PersistentSession` in `persistent.py` reads the environment again for each operation, and a project with `PLANE_ENABLED` not set to `true` gets `Plane integration disabled` and makes no hosted call. A disabled facade still starts and still answers `help`, which is served locally. Turning the switch off needs no restart. Turning it on needs none when the facade already holds an API key. The launcher decrypts `config/plane.enc.env` only when it starts an enabled facade, so restart the client after enabling a project whose facade started while the switch was off, unless `PLANE_API_KEY` was already in its environment.

The connection opens on demand. The first enabled operation opens the hosted connection and runs the MCP initialise and tool-listing handshake once. Later operations reuse it. If the settings change between calls, the owner closes the connection and opens a new one. If a transport failure ends it, the next call reconnects. Refusals that come from the toolchain's own checks, a settled answer such as an access refusal for one object, or a rate limit keep the connection open, because reconnecting would spend more requests. An HTTP 403 from the endpoint itself counts as a transport failure, so the next call reconnects.

One connection owner serialises operations. The MCP transport uses cancellation scopes that one task must open and close, so `persistent.py` runs a single worker task that takes operations from a queue. Concurrent tool calls wait their turn. After a failure the worker reports that the outcome must be checked and does not retry the operation. `session.py` is separate: it reports the checkout's non-secret enable switch for the launcher and the shell prompt without evaluating any shell text. `connection.py` holds the transport and decodes hosted results.

The project is selected from `PLANE_PROJECT`. When the facade is enabled it needs that value as a UUID in its environment, and `plane.sh mcp` exports it from `config/local.env` if it is not already set. Each verb works on that project unless the call passes an explicit `project`.

All hosted calls share a rate budget. Plane Cloud allows 60 requests a minute per API key. `rate_budget.py` counts every hosted call in a one-minute sliding window and waits before a call that would exceed the budget, which is 45 by default and set by `PLANE_RATE_BUDGET` to a whole number from 1 to 60. The count lives in a file under `$XDG_CACHE_HOME/plane-toolchain/` (or `~/.cache/plane-toolchain/`), keyed by a hash of the workspace and holding no secrets, so the facade and the CLI on one machine share it. A 429 response from Plane is shared the same way. Calls from other machines that use the same key are not counted.

[Decision 0011](decisions/0011-progressive-disclosure-of-facade-arguments.md) keeps the tool listing short: each tool names its actions, and the `help` action returns the arguments and rules of one action on request.

## Source modules

All modules are in `src/plane_toolchain/`.

| Module | Role |
| --- | --- |
| `facade.py` | The stdio MCP server and its eight tools. |
| `facade_help.py` | Per-action help text served by each tool's `help` action. |
| `cli.py`, `cli_commands.py` | The argument parser, and the table that connects each verb to its handler. |
| `task_reads.py`, `task_writes.py`, `task_removal.py` | Handlers that read tasks, create and change them, and archive or delete them. |
| `comment_verbs.py`, `config_verbs.py`, `intake_verbs.py`, `measure_verbs.py`, `module_verbs.py`, `page_verbs.py`, `project_verbs.py`, `relation_verbs.py` | The handlers of the other verb groups, one module for each group. |
| `command_support.py`, `errors.py` | What several verb groups share: task references, bodies, the check for destructive requests, and the error classes. |
| `verbs.py` | Argument tables, dispatch and the hosted contracts; `FacadeCore` lives here. |
| `persistent.py` | The single worker that owns the hosted connection. |
| `connection.py` | The Streamable HTTP transport, headers, redirect refusal and result decoding. |
| `settings.py` | Validation of the connection settings and the default endpoint. |
| `atomic.py` | The one atomic file writer, shared with the installer scripts. |
| `config.py`, `session.py` | The enable switch and the read-only status report. |
| `rate_budget.py` | The shared sliding-window call budget. |
| `lifecycle.py` | Task lifecycle transitions such as start, pause and finish. |
| `lean_reads.py`, `markdown.py` | Reads that fetch only needed fields, and the Markdown subset used in both directions. |
| `write_commands.py` | Validated task, comment and Page writes. |
| `write_outcome.py` | The shared rules that decide whether a task, Page or `raw` write was confirmed, refused or left uncertain, and the read that settles it. |
| `intake.py`, `relation_plan.py` | Intake verbs, and bulk blocked-by relation plans. |
| `config_writes.py`, `owner_gate.py` | Creating states and labels, and the owner's switch that guards them. |
| `names.py`, `ids.py` | Name resolution for states, labels and members, and identifier helpers. |
| `contract_text.py`, `raw_readback.py`, `raw_recount.py` | Hosted argument contracts, read-back for `raw` writes, and an offline count of `raw` usage. |
| `github_evidence.py`, `github_evidence_cli.py` | GitHub delivery evidence for the example workflows. |
| `measure.py`, `measure_live.py`, `measure_replay.py`, `measure_scenarios.py`, `measure_write.py` | The benchmark harness. See [benchmark-method.md](benchmark-method.md). |

## Related

- [Decision 0007](decisions/0007-local-mcp-facade.md), the local facade
- [Decision 0009](decisions/0009-settle-uncertain-writes-by-reading-back.md), reading back uncertain writes
- [Decision 0010](decisions/0010-launcher-is-a-dispatcher-with-sourced-helpers.md), the launcher
- [Decision 0011](decisions/0011-progressive-disclosure-of-facade-arguments.md), progressive disclosure of facade arguments
- [technology-stack.md](technology-stack.md), languages, dependencies and tools
