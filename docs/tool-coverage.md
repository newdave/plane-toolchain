# Upstream tool coverage

The facade covers some hosted Plane MCP actions with a verb and leaves the rest to `raw`. Agent authors and maintainers can use this page to see which is which. It lists each local tool's verbs with the hosted tool and action they use, explains how `raw` validates a call and describes the hosted contract check.

The tables are a snapshot of `src/plane_toolchain/verbs.py`. The `COVERED` mapping in that file records which hosted action each verb replaces, and the `CONTRACT` mapping records the hosted actions and arguments the verb core calls. If a table here disagrees with `verbs.py`, `verbs.py` is right.

## Hosted tools and local tools

The hosted MCP server at `mcp.plane.so` has one tool per object kind, and each tool takes an `action`. The facade has seven tools of its own (`task`, `page`, `comment`, `relation`, `project`, `module` and `intake`) plus `raw`. One local tool can use several hosted tools. The `task` tool, for example, uses the hosted `workitem`, `state`, `label` and `member` tools.

`CONTRACT` names 12 hosted tools and 66 actions. `COVERED` lists the hosted actions that have a verb of their own. A hosted action in `CONTRACT` but not in `COVERED` is one the verbs call internally or not at all, and `raw` may call it.

## Verbs and the hosted actions they use

Each verb may send more hosted requests than the one named here, for name resolution and for the read that proves a write. [Request translation and verification](request-translation.md) describes those extra requests and [Combined verbs](combined-verbs.md) lists them for the verbs that do several things in one call.

### task

| Verb | Hosted tool and action |
| --- | --- |
| `show` | `workitem` `retrieve` or `retrieve_by_identifier` |
| `list` | `workitem` `list` |
| `count` | `workitem` `count`, then a one-row `workitem` `list` when the count is zero, so a project the key cannot see is not reported as empty |
| `search` | `workitem` `search` |
| `projects` | `project` `list` |
| `states`, `labels`, `members` | `state` `list`, `label` `list`, `member` `list_project` |
| `me` | `member` `me` |
| `state_show`, `label_show` | `state` `retrieve`, `label` `retrieve` |
| `types` | `workitem_type` `list` |
| `history` | `workitem_activity` `list` |
| `pql` | `get_pql_reference`, which has no actions |
| `label_tasks` | `label` `list` to find the label, then `workitem` `list` with the PQL filter `label = "<label UUID>"` |
| `create` | `workitem` `create`, and with its options `module`, `workitem_relation`, `workitem` `manage_label` and `manage_assignee` |
| `update` | `workitem` `update`, `manage_label` and `manage_assignee`, or the section replacement path |
| `repair` | `workitem` `list`, `retrieve` and `update`, and `project` `list` or `retrieve` for a bulk run |
| `archive`, `delete` | `workitem` `archive`, `workitem` `delete`, with `workitem` `list_archived` and `retrieve` to check the result |
| `archived` | `workitem` `list_archived` |
| `unarchive` | `workitem` `archive` with `archive` false, with `workitem` `list_archived` and `retrieve` to check the result |
| `start`, `pause`, `block`, `unblock`, `finish` | `workitem` `retrieve` or `retrieve_by_identifier`, `update` and `manage_label`, `state` `list`, `label` `list`, and `workitem_comment` `list` and `create` |
| `state_create`, `state_update`, `state_delete` | `state` `create`, `update`, `delete` |
| `label_create`, `label_update`, `label_delete` | `label` `create`, `update`, `delete` |

### page

| Verb | Hosted tool and action |
| --- | --- |
| `list` | `page` `list` |
| `show` | `page` `retrieve` |
| `create` | `page` `create`, and with `task` also `page` `list_workitem_pages` and `attach_to_workitem` |
| `patch` | `page` `retrieve`, then `page` `update` |
| `link` | `page` `retrieve`, `list_workitem_pages` and `attach_to_workitem` |
| `attached` | `page` `list_workitem_pages` |
| `archive`, `delete` | `page` `archive`, `page` `delete` |
| `unlink` | `page` `detach_from_workitem` |

### comment, relation, project, module and intake

| Local tool and verb | Hosted tool and action |
| --- | --- |
| `comment list`, `show`, `add`, `update`, `delete` | `workitem_comment` `list`, `retrieve`, `create`, `update`, `delete` |
| `relation list`, `add`, `delete` | `workitem_relation` `list`, `create`, `delete` |
| `relation plan` | `workitem` `retrieve_by_identifier`, then `workitem_relation` `list` and `create` |
| `project create`, `update` | `project` `create`, `update`, with `project` `retrieve` when the response does not prove the write |
| `project archive`, `unarchive` | `project` `archive`, `unarchive` |
| `project list` | `project` `list` |
| `project show` | `project` `retrieve` |
| `project features` | `project` `get_features` |
| `project members` | `member` `list_project` |
| `project worklog_summary` | `project` `worklog_summary` |
| `project update_features` | `project` `update_features`, with `get_features` when the response does not prove the write |
| `module list`, `show` | `module` `list`, `retrieve` |
| `module tasks` | `module` `list_workitems` |
| `module create`, `update` | `module` `create`, `update` |
| `module add`, `module remove` | `module` `manage_workitems` |
| `module archive`, `unarchive`, `delete` | `module` `archive`, `unarchive`, `delete` |
| `intake list`, `show`, `add`, `delete` | `intake` `list`, `retrieve`, `create`, `delete` |
| `intake accept`, `decline`, `snooze`, `duplicate` | `intake` `update` |

`project list` and `project show` read the project list and one project. `project show` is lean, so `raw` `project` `retrieve` is still the way to read fields such as `timezone`. `project features` reads `get_features`, and `project members` reads the same member list as `task members`. The `intake add`, `accept`, `decline`, `snooze` and `duplicate` verbs first read the project's feature switches with `project` `get_features`, and refuse to continue when Intake is off.

## What raw still reaches

These hosted actions are in `CONTRACT` but have no entry in `COVERED`, so `raw` accepts them: `workitem` `manage_assignee`, `manage_label` and `search`, `project` `get_features`, `list` and `retrieve`, `page` `list_workitem_pages`, `state` `list`, `label` `list`, `member` `list_project` and `me`, `workitem_type` `list`, `workitem_activity` `list`, and `module` `list_workitems`. Several of them have a verb that uses them internally, such as `task search`.

`raw` also reaches hosted tools that `CONTRACT` does not name, such as the `cycle` tool. The hosted listing decides what exists. Some covered tools leave part of their actions to `raw`: any `workitem` `update` that sets only fields the verbs do not cover, such as `target_date`. A `project` `update` or `update_features` call with fields the project verbs do not cover is accepted only when the owner's switch (`PLANE_AGENT_CONFIG_WRITES`) is on.

## How raw checks a call

`raw` takes `tool`, `action` and `arguments`, with optional `project`, `destructive` and `full`. The facade fetches the live hosted tool listing once per session and keeps it. `raw` runs the checks below against that listing before it sends anything, and the first failure stops the call.

1. A call to an action that is destructive by name or by argument is refused unless `destructive` is the JSON boolean `true`. The test covers action words such as `archive`, `delete`, `remove`, `detach` and `unlink`, arguments that carry such words, a null inside an update body, and a list sent to an update, which would replace the stored set.
2. A `project_id` in the arguments must match the configured project, or the call must name another with `project`. A mismatch is refused.
3. An action that a verb covers is redirected: the error reads `Use task show`, `Use comment add` and so on, naming the verb from `COVERED`. A mixed `update` that changes both verb-covered and raw-only fields is refused with `Separate verb-covered updates from raw-only updates`.
4. The tool must exist in the hosted listing, the action must be in the tool's `action` enum, and `action` must not appear inside `arguments`. A hosted tool with no `action` parameter takes the action `read`.
5. When the hosted description documents `project_id` for the action and the call gave none, `raw` inserts the configured project, because an optional `project_id` would otherwise search the whole workspace.
6. Every argument must be a property of the hosted input schema, and the arguments must validate against that schema.
7. Sparse reads need `fields`. For `workitem` `list`, `list_archived`, `retrieve`, `retrieve_by_identifier` and `search`, for `module` `list_workitems` and for `cycle` `list_workitems`, `raw` refuses a call without a non-empty `fields`, and it refuses `fields` on an action that does not take it. A list of strings is accepted and joined with commas.
8. Every `*_html` argument must be Markdown. `raw` converts it to HTML, and HTML tags in the text are refused.

After the request, `raw` verifies a `create` or `update` when the hosted tool also documents a `retrieve` action, as [Request translation and verification](request-translation.md#write-verification) describes. Results come back as Markdown with the redundant `*_stripped`, `*_binary` and `*_json` copies of a body removed. Pass `full` as `true` to keep those copies.

## The hosted contract check

The verbs rely on hosted action and argument names. `check_contract` compares every action in `CONTRACT` with the hosted listing. It reports an action that the tool's `action` enum lacks, an argument the hosted description does not list for that action, and a tool or `action` property that is missing. The hosted description normally lists each action's own arguments. When it lists none for an action, the check falls back to the tool-wide schema properties. That check is weaker, because another action of the same tool may still accept the argument, so the output reports those actions as `fallback`.

When the facade starts a session, a background task runs this check once. It never delays or fails a request, and a project with the integration switched off makes no hosted call. The check logs to standard error and never raises an exception:

```text
plane facade: hosted contract check: Hosted contract missing workitem.update.parent
plane facade: hosted contract checked tool-wide only for module.list_workitems
```

The first line appears when arguments or actions are missing or the check itself fails. The second appears when some actions could be checked only tool-wide.

You can run the same check by hand, without starting the server:

```sh
mise exec -- uv run --locked python -m plane_toolchain.facade --check-contract
```

It needs the same environment as the facade, which the launcher normally supplies. The command makes read-only hosted requests, prints one JSON object on success and exits with 0.

```json
{"actions": 66, "status": "ok", "tools": 12}
```

On drift it prints the message to standard error and exits with 1. A `fallback` list in the output means the weaker check ran for those actions. Run the check after Plane changes its hosted tools, and when a verb starts to fail with an unsupported-argument error.

## Related

- [Request translation and verification](request-translation.md)
- [Combined verbs](combined-verbs.md)
- [Facade reference](facade.md)
- [Safety model](safety-model.md)
