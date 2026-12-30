# Plane Toolchain

Plane Toolchain connects coding agents, terminals and GitHub Actions to Plane Cloud. It runs a local MCP server, the facade, in front of Plane's hosted MCP server. Your agent sees eight small tools (`task`, `page`, `comment`, `relation`, `project`, `module`, `intake` and `raw`) in place of the hosted tool listing, and a CLI runs the same verbs from a terminal.

[Quickstart](#quickstart) · [Measured impact](#measured-impact) · [Documentation](#documentation)

## What the facade does

The facade runs on your machine and forwards requests to Plane Cloud with your Plane API key. Your team keeps working in the same Plane workspace, and nothing changes on the Plane side.

The facade keeps Plane traffic out of the agent's context. An agent can ask for selected task fields, read one section of a description, read up to 10 tasks in one call or count matching tasks without fetching their bodies. Task descriptions, Pages and comments come back as Markdown. [Request translation and verification](docs/request-translation.md)

Blocking a task or patching one heading of a Page is a single call. The facade makes the Plane requests and checks the stored result, so the agent never reads a task, Page, comment or module back after a write. A write that the stored state does not confirm is reported as an error, never as a success. An error says why the call failed, with recognisable keys, URLs and email addresses removed, and a mistyped argument name is answered with the accepted names. [Write verification](docs/facade.md#write-verification) · [Combined verbs](docs/combined-verbs.md)

MCP and the CLI follow the same rules. They share one verb core and one local rate budget. Archive and delete verbs need an explicit `destructive` flag. Intake triage and changes to project states, labels and settings are refused until the owner opts in. [Safety model](docs/safety-model.md)

## Quickstart

You need Python 3.12 or later, [uv](https://docs.astral.sh/uv/), a Plane Cloud API key, your workspace slug and your project UUID. [Where to find the slug and UUID](docs/project-install.md#finding-the-workspace-slug-and-project-uuid)

1. Download `plane-mcp-cloud-vX.Y.Z.zip` from the [latest release](https://github.com/newdave/plane-toolchain/releases/latest), [check the download](docs/project-install.md#check-the-download) and extract it. From the directory that holds the extracted folder, run the installer with your version, project path, workspace slug and project UUID.

   ```sh
   sh plane-mcp-cloud-vX.Y.Z/apply.sh /path/to/your/project \
     --workspace YOUR_WORKSPACE_SLUG --project YOUR_PROJECT_UUID
   ```

2. Enter the key at the installer's hidden prompt if you use sops and age. Otherwise supply `PLANE_API_KEY` from your secret manager to the process that starts your MCP client. [Credential setup](docs/project-install.md#what-a-consumer-machine-needs)
3. Enable the integration and restart your MCP client.

   ```sh
   cd /path/to/your/project
   bash .plane/plane.sh enable
   ```

4. Ask the client to use the project's `plane` MCP server to show the name and priority of an existing task. In an empty project, ask it to list the first page of tasks. A successful response confirms that the client can reach Plane. [Usage walkthroughs](docs/usage.md)

The installer puts the launcher `.plane/plane.sh` and its four helper files in `.plane/lib/` into your project. Commit them together, because the launcher stops with a clear message if a helper is missing. Run `update` to restore one. It also copies the toolchain into your user data directory and, when [mise](https://mise.jdx.dev/) is installed, runs `mise trust` there so that mise accepts the copy's `mise.toml`. [Toolchain location](docs/project-install.md#toolchain-location) explains both steps.

If you are already connected, see how to [upgrade an existing install](docs/project-install.md#updating-an-existing-installation) or [migrate from hosted OAuth](docs/project-install.md#migrating-from-the-hosted-oauth-install). For [self-hosted Plane](docs/project-install.md#selecting-self-hosted-plane) or standalone stdio, use the matching release archive and its `INSTALL.md`. If something fails, start with [Troubleshooting](docs/troubleshooting.md).

## Measured impact

The tool listing is 95% smaller. On 19 December 2026, at revision `9f70f00` (release 0.29.0), `plane measure` counted 77,852 bytes for the hosted listing and 3,735 bytes for the eight-tool facade listing. The facade's tool descriptions hold only the action names. Each tool's `help` action returns the arguments of an action when an agent first needs them, which costs one extra call. Context use depends on which schemas your client loads.

```text
Tool listing size (% of the hosted listing)
Hosted  ████████████████████  100%
Facade  █                       5%
```

A 22-scenario benchmark used 95% to 97% fewer estimated request and response tokens. One Plane Cloud run on 12 December 2026 compared an earlier facade build with two direct-access profiles. The expert profile requested sparse fields and reused identifiers. The typical profile fetched full results and ran its own lookups and verification reads in each scenario.

```text
Estimated request and response tokens (each block ≈ 4,000)
Direct, typical  ███████████████████  75,773
Direct, expert   █████████            37,302
Facade           ▌                     1,992
```

The facade completed the scenarios in 22 agent-facing calls, compared with 28 for the expert profile and 65 for the typical profile. The estimates use bytes divided by four and exclude setup, tool definitions and conversation context. Some facade calls took longer individually because they combined several hosted requests.

[Benchmarks](docs/benchmarks.md) holds every published figure with its provenance and the steps to reproduce a run. The [benchmark method](docs/benchmark-method.md) describes how the harness measures.

## Documentation

The [documentation index](docs/README.md) lists every chapter. These are the ones most readers want first.

| To do this | Read |
| --- | --- |
| Understand the parts and how a request flows | [Architecture](docs/architecture.md) |
| Install, upgrade, revert or remove the integration | [Project installation](docs/project-install.md) |
| Set credentials, clients and project controls | [Configuration](docs/configuration.md) |
| Walk through tasks, Pages, comments and Intake | [Usage](docs/usage.md) |
| See how agents select, verify and complete work | [Agent workflow](docs/agent-workflow.md) |
| Gate pull requests and record delivery evidence | [GitHub Actions](docs/github-actions.md) |
| Fix a failing install or call | [Troubleshooting](docs/troubleshooting.md) |
| Learn what stops an agent doing damage | [Safety model](docs/safety-model.md) |
| Look up MCP tools, actions and examples | [Facade reference](docs/facade.md) |
| Run the same verbs from a terminal | [Plane CLI](docs/cli.md) |
| Look up launcher modes, exit codes and environment variables | [Reference](docs/reference.md) |
| Read why the design is the way it is | [Design decisions](docs/decisions/README.md) |

## Contributing

For local development, install [mise](https://mise.jdx.dev/) and follow the [contributing guide](CONTRIBUTING.md). To land a finished branch through its pull request, run `mise run git:land-pr` from the branch's worktree. [Landing a branch](CONTRIBUTING.md#landing-a-branch) explains what it checks and cleans up. See [Support](SUPPORT.md) for help, the [Security policy](SECURITY.md) for private vulnerability reporting and the [Changelog](CHANGELOG.md) for released changes.

## Licence

[MIT](LICENSE)
