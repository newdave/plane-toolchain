# Plane Toolchain

Tooling that connects a project and its coding agents to Plane Cloud. Coding agents such as Claude Code and Codex talk to Plane through a small local MCP server and a command-line interface that this repository provides. Installing it changes no running service.

## Which download to choose

Each [release](https://github.com/newdave/plane-toolchain/releases/latest) has three ZIP files. You do not need to clone this repository or install mise to use the first two. Pick the one that matches your situation:

| Download | Choose it if | What you need |
| --- | --- | --- |
| `plane-mcp-cloud-vX.Y.Z.zip` | **Most people.** Your workspace is on Plane Cloud and you want to connect an existing project to it. | Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), and a Plane API key |
| `plane-mcp-selfhosted-vX.Y.Z.zip` | You run your own Plane behind your own HTTPS MCP server. | The same as above, plus MCP server entries for Claude and Codex that you have already configured |
| `plane-mcp-stdio-vX.Y.Z.zip` | You want to run the local MCP server process itself, for example on a server or in a container, without connecting another project. | [mise](https://mise.jdx.dev/) and a Plane API key |

Release archives never contain secret files. The build fails if a local settings file, an environment file or an encrypted key file would be included.

## Install without cloning

The cloud and self-hosted downloads connect another project to Plane. For Plane Cloud:

```sh
gh release download --repo newdave/plane-toolchain --pattern 'plane-mcp-cloud-*.zip'
unzip plane-mcp-cloud-*.zip -d ~/.local/share   # this directory becomes the deployed toolchain; extract elsewhere and apply copies it here
sh ~/.local/share/plane-mcp-cloud-vX.Y.Z/apply.sh /path/to/your/project
```

Replace `X.Y.Z` with the version you downloaded. A wildcard such as `plane-mcp-cloud-v*` would pass every extracted version as extra arguments to `apply.sh` and fail once two versions are present.

Apply and update also deploy the toolchain they run from. They copy it into `${XDG_DATA_HOME:-$HOME/.local/share}` as `plane-mcp-<platform>-v<version>`, for example `~/.local/share/plane-mcp-cloud-v0.11.0`, using the same files as the release archive, and they do nothing when that directory is the one you ran them from. A copy that already holds identical files is reused. A copy with different content, for example a development clone with the same version number, is left unchanged and the installer stops with a message; pass `--replace-toolchain` to replace it. You can therefore extract the archive anywhere, and the project keeps working after you delete the extracted directory.

A new install writes no `PLANE_TOOLCHAIN` line. When `PLANE_TOOLCHAIN` is not set, the installed shim looks in `~/.local/share/plane-toolchain`, then the newest `~/.local/share/plane-mcp-*-v<version>` (compared numerically, so `v0.10.0` is newer than `v0.9.0`), then `~/Projects/plane-toolchain` and `~/src/plane-toolchain`. To pin a particular checkout on purpose, add `PLANE_TOOLCHAIN=/path/to/plane-toolchain` to `config/local.env`. The shim refuses a toolchain that lies inside the project, so a pull request cannot point it at code in the repository. [Project install](docs/project-install.md#toolchain-location) describes the search, and `doctor` reports which toolchain the shim resolves and why.

The installer is safe to review and to undo. It writes these changes into your project:

- A `plane` entry that runs `bash .plane/plane.sh mcp` in `.mcp.json`, `.codex/config.toml`, `.grok/config.toml` and `.agents/mcp_config.json`.
- A short `plane-tasks` skill under `.claude/skills` and `.agents/skills`. Its `SKILL.md` holds the rules that always apply and points to one file for each section, such as the verbs, the task lifecycle, Intake and the economy rules for agents that can reach only the hosted MCP server, which the agent reads when its work needs that section.
- A managed block in `AGENTS.md` that makes Plane the authoritative task system.
- Hook and permission settings in `.claude/settings.json` and `.codex/hooks.json`.

The installer scripts run under the `python3` on your path, which must be Python 3.11 or newer; an older one stops with a one-line message. Afterwards, set the workspace slug and the project UUID in the project's `config/local.env`, run `.plane/plane.sh enable` in the project, and restart Claude Code or Codex. The installer may also list `PLANE_MCP_URL` as unset. On Plane Cloud you can leave it unset, because the default is `https://mcp.plane.so/http/api-key/mcp`. Only a self-hosted setup needs its own value. Web and Page links on Plane Cloud use `https://app.plane.so`. To undo everything, run `python3 scripts/install_project.py revert /path/to/your/project` from the extracted directory, which restores the project's files exactly.

The stdio download runs the server itself. Follow the `INSTALL.md` inside it. Every ZIP contains an `INSTALL.md`, and [project install](docs/project-install.md) covers authentication and revert in detail.

## Your Plane API key

The local server authenticates with a Plane API key, and the key is only ever read from the environment or from a sops-encrypted file. It is never written to a plain-text file.

- When you run the installer in a terminal, it offers a hidden prompt for the key. Press Enter to skip it. If [sops](https://github.com/getsops/sops) and an age key are available, the installer encrypts the key into `config/plane.enc.env` in your project.
- The age key is found through `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE`, `${XDG_CONFIG_HOME:-~/.config}/sops/age/keys.txt` or `~/Library/Application Support/sops/age/keys.txt`.
- When the MCP server or the CLI starts through `.plane/plane.sh`, it looks for `PLANE_API_KEY` in the environment first. If it is not set, it tries the candidate sops files in a fixed order, which [project install](docs/project-install.md) lists.
- On servers, in CI and in containers, set `PLANE_API_KEY` in the environment of the process that starts Plane, for example through your secret store, the MCP client's `env` setting or `sops exec-env`.

You never need to edit a shell profile or use an operating system keychain.

## How releases are made

Releases are automated with [release-please](https://github.com/googleapis/release-please). Merged pull requests with [Conventional Commits](https://www.conventionalcommits.org/) titles (`feat:`, `fix:`, `feat!:` for breaking changes) feed one open release pull request. That pull request bumps the version in `pyproject.toml` and `uv.lock` and writes the `CHANGELOG.md` section. Merging it publishes a GitHub release, but only after the release tag is confirmed to point at the commit the archives were built from. A missing or mismatched tag leaves the release as a draft. The published release has a `vX.Y.Z` tag, the three MCP integration ZIP files and a `Pin:` line giving the release commit SHA.

- [Latest release](https://github.com/newdave/plane-toolchain/releases/latest)
- [How releases work, recovery and the dry run](CONTRIBUTING.md#releases-and-the-release-dry-run)
- [Pinning a release in your workflows](docs/github-actions.md#pinning-a-release)

## Develop from a clone

You need a clone only to work on this repository or to run its CLI. Install [mise](https://mise.jdx.dev/), then run:

```sh
mise trust
mise install
mise run setup
mise run check
mise run plane:status
```

Follow [configuration](docs/configuration.md) before enabling remote access. Status reports the checkout switch; it does not claim the server is reachable. Claude Code, Codex and Antigravity sessions opened in the clone start the Plane MCP server through `templates/project/plane.sh mcp` (configured in `.mcp.json`, `.codex/config.toml` and `.agents/plugins/plane/mcp_config.json`), which finds `PLANE_API_KEY` in the same way as an installed project: from the environment, or from `config/plane.enc.env` decrypted with sops. The prompt hook requires an activated mise zsh shell. Session hooks take effect in new client sessions.

## Install into another project from a clone

If you already work in a clone, you can run the installer from it instead of using a download.

1. Run `mise run owner:project:apply -- /path/to/project`, or `python3 scripts/install_project.py apply /path/to/project` if you do not use mise.
2. Save your API key when the installer offers to, or supply `PLANE_API_KEY` as described in "Your Plane API key" above.
3. Run `.plane/plane.sh enable` in the project, then restart the client.

The machine needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). It also needs this checkout, and mise is not required. See [Installing into other projects](docs/project-install.md).

The installer supports four clients: Claude Code, Codex, Grok Build and Google Antigravity. All four read the managed `AGENTS.md` block and the skill in `.agents/skills`. Each client also gets a `plane` MCP entry in its own configuration file: `.mcp.json` for Claude Code, `.codex/config.toml` for Codex, `.grok/config.toml` for Grok Build and `.agents/mcp_config.json` for Antigravity.

Apply also installs the example GitHub Actions workflows from `examples/github` into `.github/workflows`, alongside the rest of the integration; see [GitHub Actions](docs/github-actions.md). It never overwrites a file that already exists at one of its paths (a skill copy or an example workflow) unless you pass `--force`, which overwrites that one file and records the new copy instead.

## Update an existing install

After you download and unzip a newer release, refresh a project that is already installed with the `update.sh` script from the new release:

```sh
sh ~/.local/share/plane-mcp-cloud-vX.Y.Z/update.sh /path/to/your/project
```

You do not need to update every project at the moment you extract a new release. Installed projects pick up the newest extracted release straight away and keep working with their earlier `.plane/plane.sh` until you run `update.sh` there, while `doctor` reports the outdated shim as something to update. The supported order is therefore to extract the new release first, then run `update.sh` in each project when it suits you, and then confirm with `.plane/plane.sh doctor`. [Upgrade order](docs/project-install.md#upgrade-order) explains the steps in more detail.

From a clone, run `mise run owner:project:update -- /path/to/your/project` or `python3 scripts/install_project.py update /path/to/your/project` instead. The update replaces every installed file that still matches an earlier version, adds files that the new version introduces, and leaves any file you have edited unchanged and names it. It never changes your saved API key, and in your local settings it only changes `PLANE_TOOLCHAIN`. First it deploys the toolchain it runs from into the data directory, as described above. Then it turns an absolute path for this toolchain into the relative form. If the value names an extracted release directory such as `plane-mcp-cloud-v0.10.0`, update removes the line and reports it, so the shim finds the newest deployed release and you can delete the old directory. A value that names any other checkout is your explicit choice and is left as it is. `doctor` warns when `PLANE_TOOLCHAIN` names a release directory and a newer one is present beside it. A later revert still restores the project exactly as it was before the first install.

## Diagnose conflicting Plane configuration

A project can pick up more than one Plane configuration: a second Plane MCP server, a user-level Plane server or skill that loads in every project, both the Cloud and the self-hosted skill, an old `.plane/local.env` beside `config/local.env`, or environment variables that override the project's values. Run the doctor in the project to list them:

```sh
bash .plane/plane.sh doctor        # report problems and warnings
bash .plane/plane.sh doctor --fix  # also apply the repairs that lose nothing
```

Each finding names the file and the exact step that repairs it. The command exits with status 1 while a problem remains. A warning, such as a user-level Plane server, does not change the exit status, because you may have chosen it on purpose. The doctor never changes files outside the project and never prints secret values. See [Diagnosing conflicting configuration](docs/project-install.md#diagnosing-conflicting-configuration).

## Manage the Plane skill

The installer adds the skill that suits the project's platform: `plane-tasks` for Plane Cloud, or `plane-tasks-selfhosted` for self-hosted Plane. Run `bash .plane/plane.sh skills install`, `skills uninstall` or `skills update` in the project to add it, remove it, or refresh it to the version of the plane-toolchain checkout the project uses. See [Managing the Plane skill](docs/project-install.md#managing-the-plane-skill).

## What it provides

- **Plane CLI:** task, comment, Page, relation, module and Intake commands over the hosted MCP server. Reads return Markdown and only the fields asked for. Agents never see HTML: the facade converts every body to and from Plane's HTML, including in `raw`, where `*_html` arguments are written as Markdown and `*_html` results come back as Markdown under the base name. `raw` refuses Intake list, show, create and update, and state and label create and update, in favour of the `intake` and `task` verbs, and also fills in the configured project as `project_id` whenever the hosted action documents that argument and the caller leaves it out, so a project Page is found rather than looked up in the workspace. Writes accept Markdown, check the task description layout, send compact HTML that Plane's editor cannot turn into empty bullets, and confirm what was stored. `task repair` cleans up a task that already has empty bullets, or stored whitespace that the editor would turn into them, and `task repair --all` or `--every-project` finds and, with `--apply`, repairs every such task in the project or the workspace. The read verbs `task search`, `task projects`, `task states`, `task labels`, `task members` and `module tasks` replace the common `raw` lookups with lean results, and `task members` never prints emails. `task update` accepts a state by name or UUID, resolving a name inside the task's own project and refusing an unknown or ambiguous one before any write, and adds or removes one label by name (`--add-label`, `--remove-label`) through the hosted `manage_label` action, so other labels stay and the stored set is checked, assigns or unassigns one member by display name, email or `me` (`--assign`, `--unassign`) the same way through `manage_assignee`, sets, changes or clears the parent task with `--parent` or `--clear-parent` (also `--parent` on `task create`), refusing another project, the task itself and cycles before any write, and one `task update` call can combine any of these changes with `--name`, `--state` and `--priority`, resolving every name before the first write, applying the changes in a fixed order, checking them with one readback and naming exactly what was and was not applied if a write fails. `task me` shows the authenticated member. Lifecycle verbs (`task start`, `pause`, `block`, `unblock`, `finish`) apply the state, date and label rules, and `measure` reports payload sizes without writing. `measure --write` is a repeatable benchmark that creates labelled test objects in a named project, compares the facade with direct hosted access in tokens, calls, turns and latency, and deletes what it created. It also measures each newer read and write verb against the equivalent direct calls with a cold and then a warm name cache, runs three whole-job workflow scenarios (create and set up a task, finish a task with an evidence comment, create a Page for a task) on every path, using the facade's combined verbs when the running facade has them and separate calls when it does not, and reports the cost of each extra turn both without prompt caching and with a configurable cache-read share and price (`--cache-share`, `--cache-price`), and `mise run plane:recount -- <transcripts>` counts hosted `raw` usage in Claude and Codex transcripts as (tool, action) pairs without ever printing their content. Run it with `mise run plane:cli -- <command>`. See [Plane CLI](docs/cli.md).
- **Local MCP facade:** this checkout's Codex, Claude and Antigravity registrations expose seven stdio tools over the same verb core, with an enforced enable switch and environment-only API-key authentication. When enabled, the facade requires `PLANE_PROJECT` in its own environment; the launcher exports it from `config/local.env`. Write verbs and `page list` return short results, lifecycle verbs return the fields they confirmed so that no read is needed afterwards, `page attached` lists the Pages attached to a task as `id` and `name` rows, and the facade sends compact JSON. The `intake` tool lists, shows and adds Intake items, refusing an add that matches an existing task or pending item, and its triage verbs `accept`, `decline`, `snooze` and `duplicate` use words instead of numeric statuses, read every change back and run only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in `config/local.env`; with the switch off they are refused before any request is sent. The `task` actions `state_create`, `state_update`, `label_create` and `label_update` create and change the project's states and labels under the same switch, refuse names that would make the lifecycle verbs ambiguous, and read every changed field back; `raw` refuses state and label creates and updates so the switch cannot be bypassed. See [facade tools](docs/facade.md#intake) and [the owner's switch](docs/configuration.md#the-owners-switch-for-agent-writes).
- **Local rate budget:** the CLI and the facade count every hosted request in a sliding one-minute window shared by all local processes and wait before Plane's 60-requests-a-minute limit is reached. The default budget is 45 requests a minute; set `PLANE_RATE_BUDGET` (1 to 60) to change it. The facade adds a short `rate` note to an object result only when a call was delayed or the budget is nearly used. Requests from other machines sharing the key are still handled by the HTTP 429 reporting. See [the rate budget](docs/cli.md#the-rate-budget).
- **Project controls:** `mise run plane:enable`, `plane:disable` and offline `plane:status`.
- **Agent integration:** a zsh prompt badge and shared SessionStart status for Codex and Claude.
- **Project installer:** connects another checkout to Plane through the local stdio facade (`bash .plane/plane.sh mcp`), installs the short `plane-tasks` skill and makes Plane its authoritative task system. Plane Cloud is the default; a self-hosted Plane skill can be selected.
- **GitHub Actions:** composite actions for a pull request gate and delivery evidence, plus example workflows that take explicit task IDs or record pushed commits on the tasks their `Plane-Tasks:` trailer names. The project installer adds the examples to `.github/workflows` by default. The gate and the evidence commands read each referenced task by its Plane identifier, one hosted request per distinct ID, instead of paging through the whole project.

## Documentation

Start with the guide for the job in hand:

| To do this | Read |
| --- | --- |
| Connect, upgrade or remove a project integration | [Installing into other projects](docs/project-install.md) |
| Set up credentials, enable access or check the local switch | [Configuration and client integration](docs/configuration.md) |
| Work with tasks, comments, Pages and dependencies from a terminal | [Plane CLI](docs/cli.md) |
| Call the seven facade tools or recover from a failed request | [Local MCP facade](docs/facade.md) |
| Gate a pull request or attach deployment evidence | [GitHub Actions integration](docs/github-actions.md) |
| Understand how agents select, verify and complete work | [Agent workflow guide](docs/agent-workflow.md) |

All guides:

- [Configuration and client integration](docs/configuration.md)
- [Installing into other projects](docs/project-install.md)
- [Agent workflow guide](docs/agent-workflow.md)
- [GitHub Actions integration](docs/github-actions.md)
- [Plane CLI](docs/cli.md)
- [Local MCP facade](docs/facade.md)
- [Decision records](docs/decisions/), newest last. [0006](docs/decisions/0006-hard-cutover-to-plane-cloud-pro.md) records the move to Plane Cloud and [0007](docs/decisions/0007-local-mcp-facade.md) the local MCP facade and the write verification rule.
- [Live CLI evaluation and recommendation](docs/cli-evaluation.md) (historical)
- [Changelog](CHANGELOG.md)

The project uses Plane for scope and task status. Repository docs explain the shipped tools rather than maintaining another backlog.

## Community

- [Contributing](CONTRIBUTING.md)
- [Code of conduct](CODE_OF_CONDUCT.md)
- [Security policy](SECURITY.md): report vulnerabilities privately, never in a public issue.
- [Support](SUPPORT.md)

## License

[MIT](LICENSE)
