# Plane Toolchain

Tooling that connects a project and its coding agents to Plane Cloud through the hosted Plane MCP server. Installing this repository changes no running service.

## What it provides

- **Plane CLI:** task, comment, Page and relation commands over the hosted MCP server. Reads return Markdown and only the fields asked for. Writes accept Markdown, check the task description layout and confirm what was stored. Lifecycle verbs (`task start`, `pause`, `block`, `unblock`, `finish`) apply the state, date and label rules, and `measure` reports payload sizes without writing. Run it with `mise run plane:cli -- <command>`. See [Plane CLI](docs/cli.md).
- **Local MCP facade:** this checkout's Codex and Claude registrations expose five stdio tools over the same verb core, with an enforced enable switch and environment-only API-key authentication. See [facade tools](docs/facade.md).
- **Project controls:** `mise run plane:enable`, `plane:disable` and offline `plane:status`.
- **Agent integration:** a zsh prompt badge and shared SessionStart status for Codex and Claude.
- **Project installer:** connects another checkout to Plane through the local stdio facade (`bash .plane/plane.sh mcp`), installs the short `plane-tasks` skill and makes Plane its authoritative task system. Plane Cloud is the default; a self-hosted Plane skill can be selected.
- **GitHub Actions:** composite actions for a pull request gate and delivery evidence, plus example workflows that take explicit task IDs.

## Get started

Install [mise](https://mise.jdx.dev/), then run:

```sh
mise trust
mise install
mise run setup
mise run check
mise run plane:status
```

Follow [configuration](docs/configuration.md) before enabling remote access. Status reports the checkout switch; it does not claim the server is reachable. The prompt hook requires an activated mise zsh shell. Session hooks take effect in new client sessions.

## Install into another project

1. Run `mise run owner:project:apply -- /path/to/project`, or `python3 scripts/install_project.py apply /path/to/project` without mise.
2. When `apply` runs in a terminal it offers to save your Plane API key, encrypted with sops, in `config/plane.enc.env` (input hidden; Enter skips). Otherwise provide `PLANE_API_KEY` in the environment of the process that starts Plane (the MCP client's `env` setting, CI secrets, a container runtime or `sops exec-env`). No shell profile edit is needed.
3. Run `.plane/plane.sh enable`, then restart the client.

The installer wires Claude Code, Codex, Grok Build and Google Antigravity: each reads the managed `AGENTS.md` block and the `.agents/skills` skill, and each gets a `plane` MCP entry in its own file (`.mcp.json`, `.codex/config.toml`, `.grok/config.toml` and `.agents/mcp_config.json`).

To refresh an existing install after upgrading this checkout, run `mise run owner:project:update -- /path/to/project`, or `python3 scripts/install_project.py update /path/to/project`. Update replaces files that still match an earlier version, leaves and names any file you edited, adds new files, and never touches your local values or key. A later revert still restores the original project.

The machine needs Python 3.12+, [uv](https://docs.astral.sh/uv/) and this checkout; mise is not required. See [Installing into other projects](docs/project-install.md).

## Documentation

- [Configuration and client integration](docs/configuration.md)
- [Installing into other projects](docs/project-install.md)
- [Agent workflow guide](docs/agent-workflow.md)
- [GitHub Actions integration](docs/github-actions.md)
- [Plane CLI](docs/cli.md)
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
