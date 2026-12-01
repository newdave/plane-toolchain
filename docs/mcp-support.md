# Official MCP support

Plane Cloud is the target. Its hosted MCP server serves the official tools, and no `ce_*` tools are needed. The matrix further down describes the legacy self-hosted Plane CE instance only.

## Plane Cloud

- Endpoint for API-key auth: `https://mcp.plane.so/http/api-key/mcp`. The bridge `scripts/plane-mcp.sh` works against it unchanged (see [configuration](configuration.md)). The OAuth endpoint `https://mcp.plane.so/http/mcp` is not adopted yet.
- `page`: list (paginated), retrieve, create, update, archive, delete, `attach_to_workitem`, `list_workitem_pages` and the rest.
- `workitem_relation`: `list`, `create`, `delete`. `relation_type` is `blocking`, `blocked_by`, `start_before`, `start_after`, `finish_before` or `finish_after`. `list` returns `{"dependencies": {...}, "custom": {...}}`. Agents do not delete relations unless the task explicitly asks.
- `intake` `update` with `status`: `-2` pending, `-1` declined, `0` snoozed (needs `snoozed_till`), `1` accepted, `2` duplicate (needs `duplicate_to`). `workitem_id` is the intake record's `issue` field.
- `workitem_type` works, including the `Epic` type. PQL filters on `workitem list` work, for example `childOf("PROJ-12")`.
- The `plane` CLI calls `page` and `workitem_relation`, and exits 4 when a server does not advertise them. See [CLI](cli.md).

## Legacy CE instance

The rest of this page records what works on a Plane Community Edition server. It is kept until the CE instance is decommissioned (PTC-188). Every row is **from source, not probed**: no live Plane CE instance was called. Live probing against a scratch instance is still open (PTC-166).

Versions read, on 29 November 2026:

- MCP: `makeplane/plane-mcp-server@v0.3.7`, `plane_mcp/tools/*.py`. It lists 33 tools and 233 actions.
- SDK: `makeplane/plane-python-sdk@v0.3.3`, `plane/api/**`. It gives the HTTP path each action calls. v1 resources use `/api/v1/`; resources under `client.v2` use `/api/v2/`.
- CE: `makeplane/plane@v1.5.1`. `apps/api/plane/urls.py` mounts only `api/v1/` for the key-authenticated API. The v1 routes and their HTTP methods are in `apps/api/plane/api/urls/*.py`.

### How to read the table

- **works**: the SDK path and method are routed by CE v1.5.1.
- **404**: the path is not routed. CE serves nothing there, so the call fails with 404. The MCP server's plan-gate handling (`plan_gated`, 402) never fires on CE: CE API views contain no plan or feature-flag check, the routes are simply absent.
- **405**: the path is routed but not for that HTTP method.
- **400**: CE refuses the request on purpose.
- **extension**: a CE extension tool does the job (see [extensions](extensions.md)).

The status holds only when the call reaches that path. Details a route does not show (permissions, validation) were not checked.

### Matrix

| Tool | Actions | CE v1.5.1 | Evidence |
| --- | --- | --- | --- |
| `workspace` | `retrieve` | works, no API call (reads the token's workspace claims) | MCP `client.py` `current_workspace` |
| `workspace` | `get_features`, `update_features` | 404 | SDK `workspaces.py` `GET/PATCH <slug>/features`; not in CE `api/urls` |
| `project` | `list`, `retrieve`, `create`, `update`, `delete`, `archive`, `unarchive` | works | CE `urls/project.py` `projects/`, `projects-lite/`, `projects/<pk>/`, `projects/<id>/archive/` (POST, DELETE) |
| `project` | `worklog_summary` | 404 | SDK `projects.py` `total-worklogs`; not routed |
| `project` | `get_features`, `update_features` | 404 | SDK `projects.py` `<project>/features`; not routed |
| `member` | `me`, `list_workspace`, `list_project` | works | CE `urls/user.py` `users/me/`; `urls/member.py` `members-lite/`, `project-members/` |
| `member` | `add_to_project`, `change_project_role`, `remove_from_project` | 404 | MCP `member.py` uses `client.v2.workspaces.projects.members`; CE mounts no `/api/v2/` |
| `member` | `change_workspace_role` | 405 | SDK `workspaces.py` `PATCH members/<id>`; CE `urls/member.py` `members/` is GET only |
| `member` | `list_roles`, `retrieve_role` | 404 | SDK `roles.py` `<slug>/roles`; not routed |
| `workitem` | `list` with `project_id`, no `pql` | works | CE `urls/work_item.py` `work-items/` GET |
| `workitem` | `list` with `pql` | 400 | CE `views/issue.py` `IssueListCreateAPIEndpoint.get` rejects `pql` and `filters` |
| `workitem` | `list` without `project_id` | 404 | SDK `list_workspace` `<slug>/work-items`; CE routes only `work-items/search/` and `work-items/<identifier>/` at workspace level |
| `workitem` | `list_archived`, `archive` (also unarchive), `count` | 404 | SDK `archived-work-items`, `work-items/<id>/archive`, `work-items/<id>/unarchive`, `work-items/count`; not routed |
| `workitem` | `retrieve`, `retrieve_by_identifier`, `search`, `create`, `update`, `delete`, `manage_assignee`, `manage_label`, `read_description_image` | works | CE `urls/work_item.py`; `manage_*` is a retrieve plus an update; `read_description_image` uses `<slug>/assets/<id>/` GET (`urls/asset.py`) |
| `workitem_comment` | `list`, `retrieve`, `create`, `update`, `delete` | works | CE `urls/work_item.py` `work-items/<id>/comments/` |
| `workitem_activity` | `list`, `retrieve` | works | CE `urls/work_item.py` `work-items/<id>/activities/` |
| `workitem_link` | `list`, `retrieve`, `create`, `update`, `delete` | works | CE `urls/work_item.py` `work-items/<id>/links/` |
| `workitem_attachment` | `list`, `read`, `download_url`, `upload_from_url`, `delete` | works | CE `urls/work_item.py` `work-items/<id>/attachments/` (GET, POST, PATCH, DELETE) |
| `workitem_relation` | `list`, `create` | extension: `ce_workitem_relation` | SDK calls `<id>/dependencies/`, not routed; CE routes `<id>/relations/` (GET, POST). The official `list` also calls `client.work_items.custom_relations.*` (SDK `work-item-relations/`, not routed on CE), so it likely errors even for dependencies; `ce_workitem_relation` covers dependencies only |
| `workitem_relation` | `delete` | 404; relation deletion is unsupported by design | SDK `dependencies/<id>/`; CE `relations/` has no DELETE |
| `workitem_relation` | `list_definitions`, `create_definition`, `update_definition`, `delete_definition` | 404 | SDK `work-item-relation-definitions/`; not routed |
| `workitem_type` | `list`, `retrieve`, `resolve`, `create`, `update`, `delete`, `import_to_project` | 404 | SDK `work-item-types`, `import-work-item-types`; not routed. `resolve` fails on its first call, the type list |
| `workitem_property` | `list`, `retrieve`, `create`, `update`, `delete`, `manage_type_properties`, `list_options`, `retrieve_option`, `create_option`, `update_option`, `delete_option`, `get_value`, `set_value`, `delete_value` | 404 | SDK `work-item-properties`, `work-item-types/<id>/properties`; not routed |
| `workitem_subscriber` | `list`, `manage` | 404 | MCP `workitem_subscriber.py` uses `client.v2`; no `/api/v2/` |
| `work_log` | `list`, `create`, `update`, `delete` | 404 | SDK `work-items/<id>/worklogs`; not routed |
| `cycle` | `list`, `create`, `retrieve`, `update`, `delete`, `list_workitems`, `manage_workitems`, `transfer_workitems`, `complete`, `archive`, `unarchive` | works | CE `urls/cycle.py`; `complete` is an update of `end_date` (from source; behaviour not confirmed) |
| `module` | `list`, `retrieve`, `create`, `update`, `delete`, `list_workitems`, `manage_workitems`, `archive`, `unarchive` | works | CE `urls/module.py` |
| `label` | `list`, `retrieve`, `create`, `update`, `delete` | works | CE `urls/label.py` (project scope) |
| `state` | `list`, `retrieve`, `create`, `update`, `delete` with `project_id` | works | CE `urls/state.py` |
| `state` | the same without `project_id` (workspace scope) | 404 | SDK `workspace_states.py` `<slug>/states/`; not routed |
| `intake` | `list`, `retrieve`, `create`, `delete`, and `update` of source fields only | works | CE `urls/intake.py` `intake-issues/` |
| `intake` | `update` with `status`, `snoozed_till` or `duplicate_to` | extension: `ce_intake` | SDK calls `intake-issues/<id>/status`, not routed (MCP `intake.py` `update_status`) |
| `project_estimate` | `retrieve`, `create`, `update`, `delete`, `link`, `list_points`, `create_points`, `update_point`, `delete_point` | works | CE `urls/estimate.py`; `link` is a project update that sets `estimate` (from source; behaviour not confirmed) |
| `page` | `list`, `retrieve`, `create`, `update` | extension: `ce_page` (project Pages only) | SDK `pages.py` `<slug>/projects/<id>/pages`, not routed |
| `page` | `archive`, `delete`, `set_collection`, `list_workitem_pages`, `attach_to_workitem`, `detach_from_workitem`, and workspace Pages | 404, no replacement | SDK `pages.py`, `work-items/<id>/pages`; not routed |
| `collection` | `list`, `retrieve`, `create`, `update`, `delete`, `list_pages`, `search_pages`, `add_pages`, `remove_page`, `list_members`, `add_member`, `update_member`, `remove_member` | 404 | SDK `collections/`; not routed |
| `customer` | `list`, `retrieve`, `create`, `update`, `delete`, `list_workitems`, `manage_workitems` | 404 | SDK `customers/`; not routed |
| `customer_property` | `list`, `retrieve`, `create`, `update`, `delete`, `get_values`, `set_values` | 404 | SDK `customer-properties/`; not routed |
| `customer_request` | `list`, `retrieve`, `create`, `update`, `delete` | 404 | SDK `customers/<id>/requests`; not routed |
| `dashboard` | `list`, `retrieve`, `create`, `update`, `delete`, `copy`, `list_widget_types`, `list_widgets`, `retrieve_widget`, `create_widget`, `update_widget`, `delete_widget`, `get_chart`, `get_charts` | 404 | MCP `dashboard.py` uses `client.v2`; no `/api/v2/` |
| `view` | `list`, `retrieve`, `create`, `update`, `delete` | 404 | MCP `view.py` uses `client.v2`; no `/api/v2/` |
| `initiative` | `list`, `retrieve`, `create`, `update`, `delete`, `list_projects`, `add_projects`, `remove_projects`, `list_workitems`, `manage_workitems` | 404 | SDK `initiatives/`; not routed |
| `milestone` | `list`, `retrieve`, `create`, `update`, `delete`, `list_workitems`, `manage_workitems` | 404 | SDK `milestones.py`; not routed |
| `release` | `list`, `retrieve`, `create`, `update`, `delete`, `get_changelog`, `update_changelog`, `list_workitems`, `manage_workitems` | 404 | SDK `releases/`; not routed |
| `release_label` | `list`, `create`, `update`, `delete`, `attach`, `detach` | 404 | SDK `releases/labels/`; not routed |
| `release_tag` | `list`, `retrieve`, `create`, `update`, `delete` | 404 | SDK `releases/tags/`; not routed |
| `template` | `list`, `create`, `update`, `delete` | 404 | SDK `workitems/templates/`, `pages/templates/`, `projects/templates/`; not routed |
| `get_pql_reference` | `read` | works, no API call (static text) | MCP `get_pql_reference.py`. The syntax it describes does not work on CE |

### Notes

- **PQL does not work on CE.** `GET .../work-items/?pql=...` returns 400 with `PQL and structured filters are not supported on this Plane edition` (CE `views/issue.py`, `IssueListCreateAPIEndpoint.get`; `filters` is refused too). `workitem count` has no route at all. This confirms the note in [CLI](cli.md). Filter client-side after listing.
- **Where the matrix could be wrong.** It was derived from route tables and call sites. Check with a probe before relying on a row: 405 versus 404 on `change_workspace_role`, method handling on archived-cycle and archived-module routes, and anything where CE returns 403 for permission reasons (intake updates need the creator or an admin in v1.5.1), and the SDK v1 relations path (`work-item-relations/`) against the CE `relations/` route.
- **Review again** when CE, plane-mcp-server or plane-sdk changes. The key-auth route files `urls/work_item.py` (blob `1a1704f2…`) and `urls/intake.py` (blob `6a548045…`) are identical at v1.4.3 and v1.5.1, so `relations/` and the `work-items/` paths were already routed at v1.4.3. Run the read-only probes in PTC-166 on a scratch CE instance, never the live host, and record the tag tested.

### Epics and sub-issues on CE (PTC-170)

The server's instructions describe epics as work items of type `Epic`: resolve the type with `workitem_type resolve`, create with `type_id`, and list children with `pql='childOf("PROJ-12")'`. On CE v1.5.1 only part of that exists.

| Step | CE v1.5.1 | Evidence |
| --- | --- | --- |
| `workitem_type resolve` or `list` | 404; the type routes are not mounted | SDK `work_item_types.py`; CE `api/urls` has no `work-item-types` |
| An `Epic` type to point at | No CE v1.5.1 API route lists or creates issue types, so none can be discovered. The `IssueType` model has `is_epic`; whether an Epic type is seeded was not checked | CE `db/models/issue_type.py` |
| `workitem create` with `type_id` | Accepted if you already hold a valid `IssueType` id (`IssueSerializer.type_id`); omitted, it takes the project's default type. You cannot discover an id | CE `serializers/issue.py` |
| `childOf()` or any `pql` | 400 | CE `views/issue.py` |
| `parent` on create or update | works. The parent must be a work item in the same workspace and project (`IssueSerializer.validate`) | CE `serializers/issue.py` |
| List a parent's children | No `parent` list filter. List returns `parent` on each item, so filter client-side; `sub_issues_count` is returned on the parent | CE `views/issue.py` list queryset and `IssueSerializer` (`exclude` only the description JSON fields) |

Supported route on CE:

1. Treat any work item as the parent. Create a child with `workitem create` and `parent=<parent work item UUID>`, or nest an existing item with `workitem update` and `parent`. `parent=null` clears it.
2. To list children, run `workitem list` for the project (no `pql`), follow pagination, and keep the items whose `parent` equals the parent's UUID. `sub_issues_count` on the parent says how many to expect.
3. Do not call `workitem_type`, and do not send `pql` or `childOf()`. Say so in the plan when an epic type is wanted: CE has no way to mark a work item as an Epic through the API.

Not probed. Confirm on a scratch instance that a list response carries `parent` and `sub_issues_count` in the shape above.
