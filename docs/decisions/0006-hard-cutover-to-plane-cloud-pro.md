# 0006: Hard cutover to Plane Cloud Pro and the hosted MCP server

- **Status:** Accepted; decision 1 and the first and third consequences are superseded by 0007
  from the day the local facade ships (PTC-197).
  Decision 5 was also superseded in practice by PTC-199: the project installer now writes the
  `bash .plane/plane.sh mcp` stdio entry and the shim has an `mcp` command again, so the OAuth
  entry it describes is only recognised by `revert`. See
  [0007](0007-local-mcp-facade.md).
- **Date:** 2026-12-03
- **Follow-up tasks:** PTC-75 (cut the toolchain and consumer projects over); PTC-79
  (decommission the CE instance) is done
- **Supersedes:** 0004; decisions 1 to 3 and the cutover order of 0005. 0001 and 0003 no longer
  apply to any shipped code.

## Context

Decision 0005 moved the toolchain to Plane Cloud but kept the API-key bridge and the CE
extension code until the self-hosted instance was decommissioned. The owner has since confirmed
that the data is migrated, the self-hosted Plane CE instance and its MCP server are
decommissioned (PTC-79), and the workspace runs on a Plane Cloud Pro subscription. Nothing
remains for the CE code to serve.

## Decision

1. Agents (Claude Code, Codex) connect to the hosted OAuth endpoint
   `https://mcp.plane.so/http/mcp` directly, as an HTTP MCP server in `.mcp.json` and
   `.codex/config.toml`. Each user signs in once. There is no local bridge, no `mcp-remote` and
   no stored key for agents.
2. Headless callers (the `plane` CLI, the GitHub Actions examples and composite actions) keep the
   API-key endpoint `https://mcp.plane.so/http/api-key/mcp`, which is now the default for
   `PLANE_MCP_URL`. `PLANE_API_KEY` comes from the environment only.
3. Remove all CE-only code, tests and docs: `ce_tools.py`, the Pages backend and deploy, the MCP
   compat deploy, the workspace rename tooling, `legacy.py`, `remote.py`, `scripts/plane-mcp.sh`,
   `tools/mcp-remote`, the `owner:plane-mcp-compat:*`, `owner:plane-pages:*`,
   `owner:plane-workspace-rename:*` and `owner:plane-mcp-mounts` tasks, the Node toolchain and
   the `plane-sdk` dependency. Git history keeps them; nothing is kept for rollback.
4. Use Pro features through the official tools instead of CE workarounds: `task list --pql`
   passes a PQL filter, and `page link` uses `page attach_to_workitem` instead of a work item
   link to the Page's web address. `PLANE_WEB_URL` is removed.
5. The project installer writes the OAuth entry and drops the shim's `mcp` subcommand. Earlier
   installs (the `.plane/plane.sh mcp` entry, the earlier shim and skills) are still recognised
   by revert.

## Consequences

- `PLANE_ENABLED` is advisory for agents: the session hook and the `plane-tasks` skill tell them
  to skip Plane while it is disabled, but the OAuth connection does not pass through the switch.
  The CLI still refuses remote access while disabled.
- Consumer projects need `revert` then `apply` to switch to the OAuth entry, then one sign-in per
  user and client.
- The OAuth account's own Plane permissions apply to agents, not a shared bot key.
