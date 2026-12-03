# 0005: Cut the toolchain over to Plane Cloud and its hosted MCP server

- **Status:** Accepted; decisions 1 to 3 and the cutover order superseded by 0006
- **Date:** 2026-12-01
- **Follow-up tasks:** PTC-187 (this record and the cutover), PTC-186 (final delta migration),
  PTC-185 (signed-off migration report), PTC-188 (decommission the CE instance)

## Context

The toolchain was built around a self-hosted Plane CE instance. CE lacks several routes that the
official `plane-mcp-server` calls, so the toolchain shipped CE extensions (`ce_page`,
`ce_intake`, `ce_workitem_relation`) and owner tasks that deploy them. Work is moving to
Plane Cloud (epic PTC-175). Plane Cloud serves the official API and a hosted MCP server.

A read-only probe on 2026-12-01 found the following:

- `https://mcp.plane.so/http/api-key/mcp` accepts the headers the bridge already sends:
  `Authorization: Bearer <key>` and `x-workspace-slug`. The server reports
  `Plane MCP Server (header-http)` 3.4.11.
- It advertises the official tools, including `page`, `workitem_relation`, `intake`,
  `workitem_type` and `get_pql_reference`. It advertises no `ce_*` tool.
- `workitem_relation list` returns relations grouped under `dependencies`, the same shape the
  CE extension returned.
- The web app is on a different host (`https://app.plane.so`) from the MCP server.
- An OAuth endpoint, `https://mcp.plane.so/http/mcp`, also exists.

## Decision

1. Keep the `scripts/plane-mcp.sh` bridge and the API-key header transport for MCP clients, the
   `plane` CLI and GitHub Actions. Point `PLANE_MCP_URL` at the hosted API-key endpoint. This
   keeps one transport for local and CI use, keeps the `PLANE_ENABLED` switch and SOPS key
   handling, and needs no client changes in consumer projects.
2. The `plane` CLI calls the official `page` and `workitem_relation` tools. It still exposes no
   Page editing and no relation deletion. `page link` still adds a work item link.
3. When `PLANE_MCP_URL` is on `mcp.plane.so`, the web origin for Page links defaults to
   `https://app.plane.so`. `PLANE_WEB_URL` still overrides it.
4. The project rules and the `plane-tasks` skill direct agents to the official tools: `page`
   update for Page edits, `intake` update for triage decisions, `workitem_type` for epics and PQL
   for child lists. Page and relation deletion stay off limits unless the owner asks for that
   exact change.
5. The CE extension code, the Pages backend and their owner deploy tasks stay unchanged. They
   serve only the CE instance and are removed with it in PTC-188.

## Not decided here

- The OAuth entry (`/http/mcp`) for interactive clients. It would drop the stored key, but it
  bypasses the `PLANE_ENABLED` switch and does not serve CI. It is a follow-up.

## Cutover order

Code changes merge first; they do not change any live setting. The live switch follows PTC-186
(final delta migration) and PTC-185 (signed-off report):

1. Put the Cloud key in each checkout's `config/plane.enc.env` as `PLANE_API_KEY`.
2. In each checkout's ignored `config/local.env`, set `PLANE_MCP_URL` to the hosted API-key
   endpoint and `PLANE_PROJECT` to the project's Cloud UUID. Cloud project UUIDs differ from
   CE UUIDs; the workspace slug stays the same.
3. Set the GitHub Actions variables and secret with the `owner:github:*` tasks.
4. Rerun `scripts/install_project.py` in each consumer project, devai first, so the new skill
   is installed.
5. Set `PLANE_ENABLED=true` once a read and a reread write succeed on Cloud.

## Consequences

- Consumer projects need no MCP client change; they pick up Cloud through the toolchain.
- Installed copies of the earlier skill are recognised by digest, so revert and the outdated
  notice still work.
- Until the live switch, a checkout still pointed at CE keeps working, except `plane page` and
  `plane relation`: they now call official tools that CE does not serve, and exit 4.
