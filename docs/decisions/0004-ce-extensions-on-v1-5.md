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
- The Pages backend is the one adapter that imports Plane internals, so its symbols were
  checked one by one at v1.5.1 (`makeplane/plane@v1.5.1`; paths under `apps/api/plane/`
  unless `apps/live/` is given). The list comes from `pages_backend.py`, not from memory.
  All 14 groups below exist with the shape the adapter needs: 9 are the same as at v1.4.3
  and 5 changed in ways the adapter tolerates (marked "changed"). None is missing.

  | Symbol the adapter uses | v1.5.1 location | Result |
  | --- | --- | --- |
  | `BaseAPIView` (`api.views.base`) | `api/views/base.py:52` | changed: `initial()` now rejects a body that is not an object or array with 400. The adapter already refuses such bodies itself |
  | `ProjectPagePermission` (`app.permissions`) | `app/permissions/page.py:18`, exported `permissions/__init__.py:23` | changed: a guest who does not own the page is refused unless `guest_view_all_features` (`page.py:61-64`). The adapter already applies that rule in `visible()` |
  | `PageViewSet.permission_classes == [ProjectPagePermission]` (startup guard) | `app/views/page/base.py:80` | same, so the guard still passes |
  | `PageSerializer` and its `create` context keys `project_id`, `owned_by_id`, `description_json`, `description_binary`, `description_html` | `app/serializers/page.py:25, 71-77` | changed: `is_locked`, `archived_at`, `updated_at` and others are read-only (`:59-69`) and `create` sanitises `description_html` again (`:79-87`). The adapter sets none of those through the serializer; the double sanitising is harmless |
  | `PageDetailSerializer` | `app/serializers/page.py:148` | same fields; adds `validate_description_html` |
  | `PageBinaryUpdateSerializer` (`description_binary`, `description_html`, `description_json`) | `app/serializers/page.py:198-203` | same |
  | `page_transaction(new_description_html, old_description_html, page_id)` | `bgtasks/page_transaction_task.py:85` | same file as v1.4.3 |
  | `Page` fields `description_html`, `description_json`, `description_binary`, `owned_by`, `access`, `archived_at`, `is_locked`, `parent`, `updated_at`; `Page.save()` derives `description_stripped` | `db/models/page.py:23, 32-48, 70-77`; `updated_at` is `auto_now` (`db/mixins.py:20`) | same file as v1.4.3 |
  | `PageVersion` fields `page_id`, `workspace_id`, `owned_by_id`, `last_saved_at`, `description_*` | `db/models/page.py:158-165` | same file as v1.4.3 |
  | `project_pages__project_id` and `project_pages__deleted_at` lookups (`ProjectPage`) | `db/models/page.py:135-138` | same file as v1.4.3 |
  | `Project` (`archived_at`, `guest_view_all_features`) and `ProjectMember` (`role`, `is_active`); guest role `5` | `db/models/project.py:68, 102, 116, 260, 269, 274`; `ROLE.GUEST = 5` at `:27` | changed: `Project` gains a timezone change tracker (`:68, 168-222`) that does not touch these fields. All `db.models` exports are still present (`db/models/__init__.py:51-57`) |
  | `redis_instance()` | `settings/redis.py:9` | changed: builds the client with `Redis.from_url`; same name and no arguments |
  | Live admin channel `hocuspocus:admin` and the `force_close` message (`command`, `docId`, `reason`, `code` 4000, `originServer`, `timestamp`; reason `admin_request`) | `apps/live/src/extensions/redis.ts:28, 56-70`; `apps/live/src/types/admin-commands.ts:13, 18, 34-41`; `apps/live/src/extensions/force-close-handler.ts:36, 69` (50 ms wait) | same as v1.4.3 (`redis.ts:26`) except the client calls are awaited |
  | Live `POST /live/convert-document/` (`description_html`, `variant` `document`; reply `description_json`, `description_binary`) | `apps/live/src/controllers/document.controller.ts:17-28, 36-45`; `apps/live/src/env.ts:21` (`/live`) | same |

  `track_page_version` still reads the missing `Page.description`
  (`bgtasks/page_version_task.py:45`), so the adapter still does not queue it.
  The adapter's startup guards fail closed on drift: an import error, or a changed
  `PageViewSet.permission_classes`, stops the Django process (`RuntimeError`) instead of
  serving Pages. PTC-171 adds a startup check of the model fields the adapter uses (`Page`,
  `ProjectPage`, `Workspace`, `PageVersion`, `Project`, `ProjectMember`) and of the
  `PageSerializer.create` context keys (that check sees only `create`'s own source); the live check (PTC-166) still confirms run-time behaviour.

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
