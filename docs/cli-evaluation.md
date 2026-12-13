# CLI evaluation

This is a historical record for readers who want to know why the toolchain ships its own CLI. It reports a live test of two existing Plane command-line tools and the decision that followed. The evaluation ran against the retired self-hosted Plane CE instance. The toolchain now targets Plane Cloud only (decisions [0005](decisions/0005-plane-cloud-cutover.md) and [0006](decisions/0006-hard-cutover-to-plane-cloud-pro.md)), and the CLI described in [CLI reference](cli.md) is the toolchain's own implementation, not one of the two tools compared here.

Both tools were tested on 12 November 2026 against an authenticated Plane CE v1.4.3 deployment. The test did not require compatibility with the custom endpoint names of the time. It asked whether either tool could provide equivalent capabilities, so that the custom CE extensions could be removed.

| Capability | cpatrickalves/plane-cli 0.6.0 | plane-cli-requiem 0.3.3 |
| --- | --- | --- |
| Projects and work-item reads | Passed; 622 work items paginated | Passed in diagnostic build; 622 work items paginated |
| Modules | 50 returned; exhaustive pagination not established | 50 returned; exhaustive pagination not established |
| Comment creation | Passed; independently reread through MCP | Passed in diagnostic build; independently reread through MCP |
| Intake | Read passed with an empty queue | No command |
| Pages | Standard list, known-page read and create returned HTTP 404 | No command |
| Relations | No command | List and tree returned HTTP 401 from the internal endpoint |
| Project-local operation | Evaluation isolated config/cache through a harness | Stock CLI required a global workspace registry despite environment and project config |

## What was tested

The Python tool was `planecli` 0.6.0, release commit `ba300d49413176df0e9abcf507cdfcfe58adf3a2`, with `plane-sdk` 0.3.2 and Python 3.11 or newer. The harness relocated the config and cache storage and paced the requests. It did not change authentication or API routes.

The Rust tool, Requiem 0.3.3, was installed from its published crate with a locked build. Stock operation stopped at the required global registry, because global user configuration was outside the authorised scope. A diagnostic rebuild changed only the selection of the configuration directory, so that it used an isolated directory. The Requiem results in the table belong to that rebuild and not to an unmodified installation. A dummy registry key and a real environment-only key showed that the tested requests used the environment credential. The API and authentication code stayed unchanged.

The configured MCP server could read Pages and relations where the CLI requests failed with the same credentials. The test reread the persisted test comments through that server. The write evidence stays in the original private Plane evaluation task. This public record leaves out the deployment identities and the task contents.

## Decision

Neither CLI replaces the CE extensions. The Python CLI is the better optional standalone fallback for supported public API operations. Requiem requires a global registry and cannot reach CE relations, so it fits project-scoped operation poorly.

For this toolchain the decision was to build a thin MCP client. It translates command arguments into the existing tools, keeps their permissions and reuses the bounded transport. The first commands were task list, show and update, comments, Pages list, read and create, and relations list and add, with JSON output and predictable exit codes. The business logic stays in the MCP server, and the CE extensions stayed beneath it. At the time of the evaluation, editing an existing Page remained unsupported.

The CLI that resulted is described in [CLI reference](cli.md). The GitHub automation driver calls MCP tools too, but it is separate from that CLI.

## Upstream sources

- [cpatrickalves/plane-cli](https://github.com/cpatrickalves/plane-cli)
- [plane-cli-requiem crate](https://crates.io/crates/plane-cli-requiem)
- [Official Plane MCP server](https://github.com/makeplane/plane-mcp-server)
