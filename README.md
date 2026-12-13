# Plane Toolchain

Give your coding agent a smaller, simpler way to work in Plane Cloud. Plane Toolchain runs a local MCP facade in front of Plane’s hosted MCP server. Your agent gets eight tools for working with tasks, Pages, comments, relations, projects, modules, and Intake, with access to other supported hosted actions through `raw`.

[Quickstart](#quickstart) · [Measured impact](#measured-impact) · [Documentation](#documentation)

## Why use the facade?

- **Keep more of the conversation for the work.** Ask for selected task fields, read a single section, read up to 10 tasks in one call, or count matching tasks without fetching their bodies. Task descriptions, Pages, and comments come back as Markdown. A single comment can be read or edited by its ID, and an edit is checked against the stored comment.
- **Make one call for a complete change.** An agent can block a task or patch a Page heading in one call. The facade handles the Plane requests and verifies the stored result, so an agent never reads a task, Page, comment or module back after a write. A write response that already returns the stored object is the proof and costs no extra read, and a write that the stored state does not confirm is reported as an error, never as a success. [Write verification](docs/facade.md#write-verification) Before replacing a section, it checks whether the body changed since it read it. When a state, label, assignee or parent write has an uncertain outcome, such as a rate limit or a server error, the facade reads the field back and settles the outcome itself where it can. Starting, unblocking or finishing a task can also post an evidence comment in the same call.
- **Apply the same project rules in MCP and the CLI.** Both use the same commands, including `task state_show` and `task label_show` for reading one project state or label, and share a local rate budget. The MCP facade defaults to the configured project. Intake triage, Intake deletion and changes to project states or labels, including deleting a state or label, require an owner to opt in.

The facade runs on your machine and forwards requests to Plane Cloud using your Plane API key. Your team continues to work in the same Plane workspace.

## Quickstart

You’ll need Python 3.12 or later, [uv](https://docs.astral.sh/uv/), a Plane Cloud API key, your workspace slug, and your project UUID.

1. Download and extract `plane-mcp-cloud-vX.Y.Z.zip` from the [latest release](https://github.com/newdave/plane-toolchain/releases/latest). From the directory containing the extracted folder, run the installer with your version, project path, workspace slug, and project UUID.

   ```sh
   sh plane-mcp-cloud-vX.Y.Z/apply.sh /path/to/your/project \
     --workspace YOUR_WORKSPACE_SLUG --project YOUR_PROJECT_UUID
   ```

2. Enter the key at the installer’s hidden prompt if you use sops and age, or supply `PLANE_API_KEY` to the process that starts your MCP client through your secret manager. [Credential setup](docs/project-install.md#what-a-consumer-machine-needs)
3. Enable the integration and restart your MCP client.

   ```sh
   cd /path/to/your/project
   bash .plane/plane.sh enable
   ```

4. Ask the client to use the project’s `plane` MCP server to show the name and priority of an existing task. In an empty project, ask it to list the first page of tasks. A successful response confirms that the client can reach Plane. [Example MCP call](docs/facade.md)

The installer puts the launcher `.plane/plane.sh` and its four helper files in `.plane/lib/` into your project. Commit them together, because the launcher stops with a clear message if a helper is missing, and run `update` to restore one. It also copies the toolchain into your user data directory and, when [mise](https://mise.jdx.dev/) is installed, runs `mise trust` there so that mise accepts the copy's `mise.toml`. [Toolchain location](docs/project-install.md#toolchain-location) explains both steps.

Already connected? See how to [upgrade an existing install](docs/project-install.md#updating-an-existing-installation) or [migrate from hosted OAuth](docs/project-install.md#migrating-from-the-hosted-oauth-install). For [self-hosted Plane](docs/project-install.md#selecting-self-hosted-plane) or standalone stdio, use the corresponding release archive and its `INSTALL.md`.

## Measured impact

**96% less tool metadata.** The hosted listing was **73,679 bytes**, measured with `plane measure` on 12 December 2026 at revision `fbe74d1` (release 0.24.0). The seven-tool facade listing is **3,188 bytes**, measured offline with the same compact JSON count after its tool descriptions were shortened to the action names (PTC-388). Each tool's `help` action returns the arguments of an action when an agent first needs them, which costs one extra call. Context use depends on which schemas your client loads. [CLI measurement guide](docs/cli.md)

```text
Tool listing size (% of the hosted listing)
Hosted  ████████████████████  100%
Facade  ▊                       4%
```

**95–97% fewer estimated request and response tokens in a 22-scenario benchmark.** One Plane Cloud run on 12 December 2026 compared an earlier facade build with two direct-access profiles. The expert profile requested sparse fields and reused identifiers. The typical profile fetched full results and performed lookups and verification during each scenario.

```text
Estimated request and response tokens (each block ≈ 4,000)
Direct, typical  ███████████████████  75,773
Direct, expert   █████████            37,302
Facade           ▌                     1,992
```

The facade completed the scenarios in 22 agent-facing calls, compared with 28 for the expert profile and 65 for the typical profile. The estimates use bytes divided by four and exclude setup, tool definitions, and conversation context. Some facade calls took longer individually because they combined several hosted requests. [Write benchmark and reproduction steps](docs/cli.md#write-benchmark), and the [benchmark method](docs/benchmark-method.md)

## Documentation

- Install, upgrade, or remove the integration. [Project installation](docs/project-install.md)
- Configure credentials, clients, and project controls. [Configuration](docs/configuration.md)
- Look up MCP tools, actions, and examples. [Facade reference](docs/facade.md)
- Use the same commands from a terminal. [Plane CLI](docs/cli.md)
- Reproduce and check the benchmark figures. [Benchmark method](docs/benchmark-method.md)
- Gate pull requests and record delivery evidence. [GitHub Actions](docs/github-actions.md)
- See how agents select, verify, and complete work. [Agent workflow](docs/agent-workflow.md)
- Read the design rationale for the facade and its write checks. [Architecture decision](docs/decisions/0007-local-mcp-facade.md)
- Read which writes are settled automatically after an uncertain outcome. [Decision 0009](docs/decisions/0009-settle-uncertain-writes-by-reading-back.md)
- Read why the facade's tool listing names only the actions, and each tool's `help` action gives their arguments. [Decision 0011](docs/decisions/0011-progressive-disclosure-of-facade-arguments.md)
- Read how the installed `.plane/plane.sh` launcher is split into a short dispatcher and four sourced helpers in `.plane/lib/`, and what may go into each. [Decision 0010](docs/decisions/0010-launcher-is-a-dispatcher-with-sourced-helpers.md)

## Contributing

For local development, install [mise](https://mise.jdx.dev/) and follow the [contributing guide](CONTRIBUTING.md). To land a finished branch through its pull request, run `mise run git:land-pr` from the branch's worktree; [landing a branch](CONTRIBUTING.md#landing-a-branch) explains what it checks and cleans up. See [Support](SUPPORT.md) for help, the [Security policy](SECURITY.md) for private vulnerability reporting, and the [Changelog](CHANGELOG.md) for released changes.

## License

[MIT](LICENSE)
