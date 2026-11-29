# 0004: CE extensions on Plane CE v1.5.x

- **Status:** Proposed (the owner accepts)
- **Date:** 2026-11-29
- **Follow-up tasks:** PTC-167 (this record), PTC-166 (probe a scratch v1.5.1 instance)

## Context

Each CE extension exists because the key-authenticated API of Plane CE v1.4.3 lacks a route
the official `plane-mcp-server` calls (`docs/extensions.md`). Plane CE v1.5.1 and
plane-mcp-server v0.3.7 are now current. This record asks, per extension, whether upstream
now covers it, so the extension can be retired, or has changed enough that it must change.

This is a source review. No Plane instance was called and no host was contacted, so every
finding is from source, not from a probe. Upgrading the host is out of scope and needs owner
authority.

## What was read

All paths are in `makeplane/plane` at tags `v1.4.3` and `v1.5.1` unless a repository is named.

- Mounts: `apps/api/plane/urls.py` (`api/` is `plane.app.urls`, `api/v1/` is
  `plane.api.urls`; there is no `api/v2/`).
- v1 route tables: `apps/api/plane/api/urls/__init__.py`, `intake.py`, `work_item.py`, and the
  directory listing of `api/urls/` and `api/views/` (no pages module in either).
- Intake: `apps/api/plane/api/views/intake.py`, `serializers/intake.py`.
- Relations: `apps/api/plane/api/views/issue.py` (`IssueRelationListCreateAPIEndpoint`).
- App (session) API for Pages: `apps/api/plane/app/urls/__init__.py`, `urls/page.py`,
  `app/views/base.py`, and `api/views/base.py` for the authentication classes.
- `makeplane/plane-python-sdk@v0.3.3`: `plane/api/intake.py`, `pages.py`,
  `work_items/dependencies.py`, `work_items/relations.py`.
- `makeplane/plane-mcp-server@v0.3.7`: `plane_mcp/tools/intake.py`, `page.py`,
  `workitem_relation.py`, and `pyproject.toml` (pins `plane-sdk==0.3.3`).

## Decision

Keep all four. Nothing upstream replaces them, and nothing needs to change in code.

| Extension | Decision | Why in one line |
| --- | --- | --- |
| `ce_intake` | Keep | `intake-issues/<id>/status` is still not routed, and the official tool still calls it |
| `ce_workitem_relation` | Keep | The official tool calls `dependencies/`, which is not routed; CE routes `relations/` |
| `ce_page` | Keep | The key-auth v1 API has no Pages routes |
| Pages backend adapter | Keep | Same: it supplies the only key-auth Pages routes |

### `ce_intake`: keep

- v1.5.1 routes only `intake-issues/` (GET, POST) and `intake-issues/<id>/` (GET, PATCH,
  DELETE): `api/urls/intake.py:14-23`. The file is byte-identical at v1.4.3. There is no
  `/status` route at either tag.
- The official tool still takes that path. `plane-mcp-server@v0.3.7:plane_mcp/tools/intake.py`
  sends `status`, `snoozed_till` and `duplicate_to` to `client.intake.update_status` (around
  lines 130-137). The SDK builds `.../intake-issues/<id>/status`
  (`plane-python-sdk@v0.3.3:plane/api/intake.py:113-114`). The call returns 404 on CE.
- The routed PATCH takes the same fields. `IntakeIssueUpdateSerializer` lists `status`,
  `snoozed_till` and `duplicate_to` (`serializers/intake.py:97-99` at v1.5.1), which is what
  `ce_intake` relies on.
- Behaviour upstream changed, not the route. v1.5.1 returns 403 unless the caller created the
  item or is a project or workspace admin (`views/intake.py:365-376`; v1.4.3 had no creator/admin
  403 on the update path). The triage fields are still applied only for project role above member
  (`views/intake.py:428` at v1.5.1, `:398` at v1.4.3). `ce_intake` already surfaces the 403 and rereads to detect a
  silent no-op, so no code change is needed.

### `ce_workitem_relation`: keep

- CE routes `work-items/<id>/relations/` (GET, POST) in both tags: `api/urls/work_item.py:150`.
  It has no `dependencies/` route, no relation definitions, no custom relations and no
  remove route. The `relations/` route is not new in v1.5.1.
- The official tool does not use that route. v0.3.7 `workitem_relation.py` lists and creates
  through `client.work_items.dependencies` and `custom_relations`, and manages
  `work_item_relation_definitions`. The SDK's dependencies resource calls
  `.../work-items/<id>/dependencies/` (`plane-python-sdk@v0.3.3:plane/api/work_items/dependencies.py:33-34, 53-54`),
  which CE does not route. The SDK does carry a legacy `work_items/relations.py` that uses
  the CE path, and `ce_tools.py` calls it, but the MCP tool never does.
- List now returns less. v1.5.1 lists only related items the caller can view
  (`views/issue.py`, `IssueRelationListCreateAPIEndpoint.get`, class at line 2493). The
  response shape is unchanged: relation types mapped to `{project_id, issue_id}` rows.
- Relation deletion stays unsupported: CE has no DELETE or `relations/remove` route, and
  AGENTS.md forbids adding it.

### `ce_page` and the Pages backend adapter: keep

- The key-authenticated API has no Pages at either tag. `api/urls/__init__.py` mounts asset,
  cycle, intake, label, member, module, project, state, user, work item, invite and sticky
  routes only. There is no `api/urls/page.py` and no pages view in `api/views/`.
- Pages exist only in the app API under `api/`, with routes such as
  `workspaces/<slug>/projects/<id>/pages/` (`app/urls/page.py:24, 29`;
  `app/urls/__init__.py:15, 36`). Its views authenticate with `BaseSessionAuthentication`
  (`app/views/base.py:74, 284`), while v1 views use `APIKeyAuthentication`
  (`api/views/base.py:53, 165`). An API key does not reach them.
- The official tool's SDK calls `<slug>/projects/<id>/pages` and `<slug>/pages`
  (`plane-python-sdk@v0.3.3:plane/api/pages.py:24, 41-42, 95, 114-115`), under `/api/v1/`.
  Those are not routed, so `page` list, retrieve, create and update all fail on CE.
- The adapter therefore stays the only Pages path for an API key. It adds the `ce-pages`
  routes inside Plane's Django process and keeps Plane's permissions
  (`docs/extensions.md`). Update is still the only edit path.
- The Pages backend is the one adapter that imports Plane internals. `docs/extensions.md`
  records that no import, model field, route, serializer or permission rule it uses was
  removed or renamed in v1.5.1. This review did not repeat that check.

## Consequences

- No extension is retired and no code or deployment changes. No redeploy is needed.
- `docs/extensions.md` links this record next to its v1.5.1 source-review note.
- The 403 behaviour on intake and the filtered relation list stay documented there.
- A live check is still open (PTC-166): probe a scratch v1.5.1 instance, never the live host,
  and record the tag tested. Until then each claim above is from source.
- Review again when CE, plane-mcp-server or plane-sdk changes. The signals to watch:
  an `intake-issues/<id>/status` route or an official tool that stops calling it, a
  `dependencies/` route, and any Pages routes under `api/urls/`. Any of them makes the
  matching extension a retirement candidate. Retiring one changes shipped permissions and
  needs its own decision record and owner authority.

## Alternatives considered

- **Retire `ce_intake` and use the official `intake` tool.** Rejected: `/status` is not
  routed, so the tool returns 404 on CE.
- **Retire `ce_workitem_relation` and use the official tool.** Rejected: it calls
  `dependencies/`, which CE does not route.
- **Retire the Pages adapter and use the official `page` tool.** Rejected: no Pages route
  exists under `api/v1/`, and the session-authenticated app routes do not take an API key.
- **Add a v1 Pages or intake status route by patching Plane.** Rejected as out of scope. It
  would fork upstream rather than extend the official server.
