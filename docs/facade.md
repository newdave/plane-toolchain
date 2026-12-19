# Local Plane facade

This page lists the facade's eight tools with the arguments and rules of each verb, and describes how the facade verifies writes, the published benchmark figures, connection and rate-limit behaviour, and how to start and check the facade. It is for people who configure the facade and for anyone who needs to know exactly what its tools do. For the lookup tables see the [reference](reference.md#facade-tools).

The facade is a local stdio MCP server that gives coding agents a small, project-aware interface to Plane Cloud. It sends requests to the hosted API-key MCP server and returns compact JSON, with task descriptions, Page bodies and comments in Markdown. Its eight tools share one implementation with the [CLI](cli.md).

One verb call does all the hosted work its request needs. For example, `page patch` reads the current Page, replaces the requested section, checks for an intervening edit before it writes, and verifies the stored result. The agent passes only the heading and the new Markdown, so a long Page costs little to edit. `raw` reaches the hosted actions that have no verb, under the project's controls.

```mermaid
flowchart LR
    A["Coding agent"] -->|"Local stdio MCP"| B["Plane Toolchain facade"]
    B -->|"HTTPS with Plane API key"| C["Plane Cloud MCP server"]
```

[Quickstart](https://github.com/newdave/plane-toolchain#quickstart) · [Project installation](project-install.md) · [Benchmark results](#benchmark-results)

## Tools and actions

| Tool | Actions |
| --- | --- |
| `task` | `show`, `list`, `count`, `search`, `projects`, `states`, `labels`, `state_show`, `label_show`, `label_tasks`, `members`, `types`, `history`, `pql`, `me`, `create`, `update`, `repair`, `archive`, `unarchive`, `archived`, `delete`, `start`, `pause`, `block`, `unblock`, `finish`, `state_create`, `state_update`, `state_delete`, `label_create`, `label_update`, `label_delete` |
| `page` | `list`, `show`, `create`, `patch`, `link`, `attached`, `archive`, `delete`, `unlink` |
| `comment` | `list`, `show`, `add`, `update`, `delete` |
| `relation` | `list`, `add`, `delete`, `plan` |
| `project` | `list`, `show`, `features`, `members`, `create`, `update`, `archive`, `unarchive`, `worklog_summary`, `update_features` |
| `module` | `list`, `show`, `tasks`, `create`, `update`, `add`, `remove`, `archive`, `unarchive`, `delete` |
| `intake` | `list`, `show`, `add`, `accept`, `decline`, `snooze`, `duplicate`, `delete` |
| `raw` | One supported hosted action |

Each tool takes `action` and an `arguments` object. The descriptions that `tools/list` returns give each tool's purpose and the names of its actions, but not their arguments. Every tool also has a `help` action that returns the arguments and rules. With `arguments` set to `{"action": "create"}` it describes one action, and with `{}` it describes every action of the tool. `raw` with `action` set to `help` returns the rules for `raw`. An action that a tool does not have fails with the tool's list of actions. When the name is a common guess for a verb the tool has, such as `get` or `retrieve` for `show`, the error also names that verb.

The facade answers `help` itself, so it makes no request to Plane and works before any connection is open. An unknown action or an unsupported argument is refused with a message that ends with `see help`. [Decision 0011](decisions/0011-progressive-disclosure-of-facade-arguments.md) explains why the arguments live in `help` and not in the listing.

The rules that matter on every call stay in the server instructions that clients load at the start of a session. Destructive actions need `destructive` set to `true`, and only when the owner asks. Configuration writes and Intake triage are refused unless the owner has set `PLANE_AGENT_CONFIG_WRITES=true`.

An optional `project` UUID selects an explicit project. Without it the configured project is used. References accept task UUIDs or identifiers such as `ABC-12`. Lists keep their pagination unless `complete` is `true`.

### Read a task

This `task` call reads one task's name and priority. It changes nothing, so it is a safe way to check a new client connection.

```json
{
  "action": "show",
  "arguments": {
    "ref": "ABC-12",
    "fields": "name,priority"
  }
}
```

`task show` accepts either one `ref` or a list of up to 10 references. A single `ref` returns the task itself. A list returns `{"tasks": [...]}` with one entry per reference, in the order given. Each readable task carries its fields plus a `ref` key. A reference that is malformed or cannot be found becomes `{"ref": ..., "error": ...}` and does not fail the others. `fields` and `section` apply to every task in the list. The facade reads the tasks one after another, so each request stays inside the shared rate budget. A list of more than 10 references, an empty list or a list that holds anything other than strings is refused before any request is sent.

`task show` and `task list` return a task's Markdown body in a `description` field when `fields` names `description`. The older name `description_html` is still accepted as a deprecated alias for the same request, and it returns the same `description` field. A client that talks to the hosted server without the facade has to convert Markdown to compact HTML itself, because the hosted server accepts only HTML.

Wherever a verb takes `fields` (`task show`, `task list`, `task label_tasks`, `module tasks` and the `raw` hosted reads that support it), the value is a comma-separated string such as `name,priority` or a list of strings such as `["name", "priority"]`. The facade joins a list into the string form before it makes the hosted request. A list that contains anything other than strings is refused.

### Edit a task section

This `task` call replaces the Acceptance section.

```json
{
  "action": "update",
  "arguments": {
    "ref": "ABC-12",
    "section": "Acceptance",
    "markdown": "- The check passes"
  }
}
```

`page patch` and a `task update` section replacement read the body again immediately before they write. When another client has changed it, they refuse with a conflict error, so they do not overwrite an edit that landed before that second read.

### Create and update tasks

`task create` needs `name`, `priority` and `markdown`. It also accepts these arguments.

- `state`, a state name or UUID.
- `labels` and `assignees`, lists of label names and of member names, email addresses or `me`.
- `start`, set to `true`, which applies the rules of `task start` and cannot be combined with `state`.
- `parent`, a task identifier such as `PTC-3` or a UUID in the same project.

The facade resolves every name before it creates the task, so an unknown name creates nothing. It refuses `awaiting-decision` as a label, because `task block` and `task unblock` own that label. After creation the steps run once each, in the order parent, module, dependencies, state, labels, assignees and start. The result holds the new `id` together with the stored `state`, `labels`, `assignees` and `start_date`. When a step fails after the task exists, the error gives the new task's `id`, the step whose outcome is unknown and the steps not attempted. Nothing is retried.

`task update` takes `ref` and one of two kinds of change. It can change fields, or it can replace one Markdown section. A section replacement stands alone and cannot be combined with another change.

- `name`, `state` and `priority`. `state` is a state name or a state UUID of the task's own project.
- `add_label` or `remove_label`, the exact name of one label of the task's own project. The hosted `manage_label` action adds or removes only that label, so the task's other labels are never replaced, and the verb never touches `awaiting-decision`. The facade reads the stored labels back and compares them before it returns.
- `assign` or `unassign`, one member given as a display name, an email address or `me`, resolved against the members of the task's own project. The two can be given together for two different members. The call is refused when both name the same member. The hosted `manage_assignee` action receives only that member's id, so the other assignees are never replaced. An unknown, ambiguous or non-member name is refused before any write, and error messages list display names only. The facade reads the stored assignees back and compares them.
- `parent`, or `clear_parent` set to `true` to remove the parent. The verbs never accept a null parent, and `parent` and `clear_parent` cannot be given together. The facade refuses a parent before any write when it is in another project, is the task itself or would make the task its own ancestor. It verifies the stored parent from the write response or from one readback.

One `task update` call can combine `name`, `state`, `priority`, `add_label`, `remove_label`, `assign`, `unassign` and `parent` or `clear_parent`. The facade resolves every name before the first write, so an unknown name changes nothing. The writes then follow a fixed order: one hosted `update` with the fields and the parent, one `manage_label` call, and `manage_assignee` calls to assign and then to unassign. One readback compares every requested change, and the result holds the task `id` and each changed field as stored. A call with a single kind of change returns the same result as it did before changes could be combined.

When a write fails part of the way through, the error names the changes that were applied, the change that failed and whether Plane refused it or its outcome is unknown, and the changes that were not attempted. The facade never retries a write whose outcome is unknown, so read the task before you repeat the call.

`task me` takes no arguments and returns the authenticated member's `id` and `display_name`, never an email address.

`task repair` takes either `ref`, which repairs one task, or `all` (the project) or `every_project` (the workspace) set to `true`. The bulk forms only report the affected tasks unless `apply` is also `true`. The [CLI documentation](cli.md#repair-damaged-descriptions) describes what repair changes and how it reports.

`task archive` and `task delete` take `ref`, a UUID or an identifier such as `PTC-12`, and `destructive` set to the JSON boolean `true`. Use them only when the owner asks for that exact change, and prefer `archive`, which can be undone, to `delete`. Without `destructive` the call is refused before any request to Plane, with the same message `raw` gives.

- `archive` accepts only a task whose state is in the `completed` or `cancelled` group. It refuses any other task with a message that nothing changed, because Plane answers HTTP 400 for it. It confirms the archive by reading the project's archived list, because Plane answers a retrieve of an archived task with HTTP 404.
- `delete` refuses a task that is archived. Unarchive it first with `unarchive`. It confirms the delete with a follow-up read.
- Both return the task identifier, `id` and `name`, a `status` of `archived`, `deleted`, `already archived` or `already absent`, and a `verified` sentence that says what the follow-up read showed. It says either that `archived_at` is set or that the read answered HTTP 404 or 403 for a task that is gone.
- A task already in the wanted condition is left unchanged and nothing is sent. If the read afterwards contradicts the change, the verb fails.

`task archived` lists the archived tasks in the shape of `task list`, with `fields`, `per_page`, `cursor`, `pql` and `complete`. Unless you pass `fields`, each row shows the name, state, priority and `archived_at`.

`task unarchive` takes `ref`, a UUID or an identifier such as `PTC-12`, and needs no `destructive` flag, because Plane unarchives through the same `archive` action with `archive` set to false and the change can be undone by archiving again. It finds the task in the archived list, since Plane answers a retrieve of an archived task with HTTP 404. A task that is not archived is left unchanged and nothing is sent, with a `status` of `already open`. Otherwise it sends one unarchive and confirms that the task left the archived list and can be read again, and it returns the task identifier, `id`, a `status` of `unarchived` and a `verified` sentence. A task found in neither place is refused.

### Search and lookups

`task search` takes `query` and returns `results` with each match's `id`, `identifier` and `name`, limited to the configured project. `other_projects_omitted` counts the matches dropped from other projects. The hosted search refuses a project, a page size and a cursor, ignores `fields`, and returned at most ten matches in probes run for this project. The facade therefore searches the workspace and filters the matches by the project each one names. Search results have no cursor to follow.

`task projects` returns the workspace's projects as `id`, `identifier` and `name`. `task states` returns the project's states as `id`, `name` and `group`. `task labels` returns its labels as `id` and `name`. `task members` returns its members as `id`, `name` and `role`, without email addresses. These four take no arguments and follow every page. `module tasks` takes `module_id` and the same `fields`, `per_page`, `cursor` and `complete` arguments as `task list`, and returns the module's tasks as lean rows. These six actions added no tool, so the compact `tools/list` response grew by 245 bytes, from 4,279 to 4,524.

### Paged lists

The paged list verbs `task list`, `task label_tasks`, `task history`, `comment list`, `module tasks` and `intake list` return the same shape.

- `results` holds the rows of the page.
- `total_count` is the number of matching items as the hosted service reports it, or the number of rows when it reports none.
- `next_cursor` is present only when another page exists.

Pass `next_cursor` as `cursor` in the next call to read the following page, and stop when the result has no `next_cursor`. The facade does not return the rest of the hosted paging envelope. With `complete` set to `true`, or when `intake list` filters by `status`, the result is the plain list of every row. `module list`, `page list` and `relation list` already read every item. They return a plain list or their own grouped shape and have no paging fields.

### Comments

`comment list` takes `ref`, `per_page`, `cursor` and `complete`. It returns each comment as a row with four fields: `id`, the Markdown `comment`, `created_at` and `author`. The `author` is the commenter's display name, which the facade looks up once in the project's member list for the whole call, so a long list costs no extra hosted request per row. If the project does not list that member, `author` falls back to the member's id. The facade does not return the hosted workspace, project, issue, actor and audit fields or the plain-text and JSON copies of the body.

`comment add` takes `ref` and a Markdown `body`. It checks the stored body and returns only the new comment's `id` and `created_at`.

`comment show` takes `ref` and `comment_id` and returns the same four-field row for that one comment, with the body as Markdown and never as HTML. The hosted service answers HTTP 404 both when the comment does not exist and when it belongs to a different task than the one named. `comment show` therefore reports that answer only as "Comment not found on this task", and it does not claim the comment exists nowhere.

`comment update` takes `ref`, `comment_id` and a Markdown `body`. It refuses a body that is HTML before any request, replaces the comment, and returns the comment `id` and `updated_at` after it checks the stored body against the one it sent. A stored body that differs, or a response that one follow-up retrieve cannot check, is a read-back error. A comment that is not on the named task is reported as not found on this task, and nothing changes.

`comment delete` takes `ref` and `comment_id`, and also needs `destructive` set to the JSON boolean `true`. Use it only when the owner asks for that exact removal. Without `destructive` the call is refused before any request to Plane, with the same message `raw` gives. The verb reads the task's comments and deletes the comment only when that read shows it. A comment that is already absent from this task is left unchanged and nothing is deleted. The verb reports a comment of another task the same way. The verb then reads the comments again. Its result gives the `task`, the `comment` id and whether it was `deleted` or `already absent` from this task. If the follow-up read still shows the comment, the call fails.

### Pages

`page create` takes `name` and a Markdown `body`, with optional `parent_id`, `access` (`0` or `1`) and `task`. `task` is a task identifier such as `PTC-12` or a task UUID in the Page's project. With `task`, the facade resolves the task before it creates the Page, so an unknown task creates nothing. It then attaches the new Page with the same `attach_to_workitem` action and the same reread of the attached Pages that `page link` uses, and the result adds `attached` and `task_id`. When the Page is created but the attachment fails or is not confirmed, the result keeps the Page `id`, sets `attached` to `false` and carries an `attachment_error` and a `note` that says the Page was not attached. Retry with `page link` and do not create the Page again.

`page patch` takes `page_id`, `body`, and one of `section` or `append_section`. The `page` tool calls its Markdown body `body` throughout. `page create` takes `body`, `page patch` takes `body` and `page show` returns `body`. Earlier releases named the `page patch` argument `markdown` and the `page show` result `description`. A call that still sends `markdown` is refused as an unsupported argument.

`page list` returns lean rows without null fields.

`page attached` takes `task`, a work item UUID or identifier, and returns the Pages attached to it as a list of rows with `id` and `name`. It is read-only and returns an empty list when nothing is attached.

`page archive` and `page delete` take `page_id` and `destructive` set to the JSON boolean `true`. `page unlink` takes `page_id`, `task` and `destructive`. Use them only when the owner asks for that exact removal. Each refuses before any request to Plane, with the same `Destructive hosted action; pass destructive true only when asked` message that `raw` gives. Each makes one change and then reads again to confirm it. The result carries `page_id`, `title`, a `status` and a `verified` sentence.

- `archive` reports `archived` or `already archived` and requires `archived_at` on the follow-up read. That works because Plane Cloud keeps an archived Page retrievable in its project, as a live check on 12 December 2026 confirmed.
- `delete` works only on an archived Page, so call `archive` first. It reports `deleted` or `already absent`. It fails with a message that nothing changed when Plane refuses the delete and the Page is still stored, which Plane Cloud has done for a workspace.
- `unlink` finds the link id in the task's attached Pages, detaches it, reports `unlinked` or `already unlinked`, and requires the follow-up `attached` read to omit the Page. Only the link is removed, and the Page remains.

### Relations

`relation list` returns related tasks grouped by relation type, each with `id`, `identifier` and `name`, without empty groups. `relation add` returns the task, the relation type and the related task IDs.

`relation delete` takes `ref`, `others` and an optional `type` (default `blocked_by`), like `add`, and also needs `destructive` set to the JSON boolean `true`. Use it only when the owner asks for that exact removal. Without `destructive` the call is refused before any request to Plane, with the same message `raw` gives. The verb reads the task's relations, deletes each named relation that is present and treats one that is already absent as unchanged, then reads the relations again. Its result lists each relation with the task, the related task, the type and whether it was `deleted` or `already absent` from this task. If the follow-up read still shows a relation, the call fails.

### Project

The `project` tool changes the project itself. Each `project` action takes the optional `project` argument, a project UUID, to act on a project other than the configured one.

- `project list` is a read that lists the workspace's projects as `id`, `identifier` and `name`, the same rows as `task projects`. It takes no arguments.
- `project show` is a read that returns the project's `id` with the `name`, `identifier`, `description` and `archived_at` that hold a value. `raw` `project` `retrieve` still returns the full object, with fields such as `timezone` and `network`.
- `project features` is a read that returns the project and the state of each feature switch as `true` or `false`. It names every switch the hosted `get_features` action reports, including `cycles`, `modules`, `views`, `pages` and `intakes`, which `update_features` can change, and the others that only `raw` can change. It takes no arguments.
- `project members` is a read that lists the project's members as `id`, `name` and `role`, without email addresses. It returns the same list as `task members`, through the same name cache, and takes no arguments.
- `project create` takes `name` and `identifier` and the optional `description`.
- `project update` takes `name` or `description`.
- `project unarchive` takes no arguments.
- `project update_features` takes any of `cycles`, `modules`, `views`, `pages` and `intakes` as `true` or `false`.
- `project archive` takes `destructive` set to the JSON boolean `true`, only when the owner asks.
- `project worklog_summary` is a read that returns the project's logged time totals.

`list`, `show`, `features` and `members` are reads, so the owner's switch does not apply to them. `create`, `update`, `unarchive` and `update_features` change shared configuration, so the facade refuses them unless the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in `config/local.env`, in the same way as the state and label verbs. `archive` is not behind the owner's switch. Project `delete` has no verb and stays available only through `raw`.

Each write is verified from the stored response and read back only when the response cannot prove it. For archive and unarchive the proof is `archived_at`. For the others it is the sent values, and `get_features` is the read for features. The argument names match the hosted `project` schema as Plane Cloud listed it on 12 December 2026, and the contract check reports any later drift.

If Plane answers `archive` without `archived_at` and then refuses the read-back with HTTP 403 or 404, as it does for an archived module, the verb exits with code 5 and asks you to check the remote state, because the archive may have happened. A live check on Plane Cloud on 13 December 2026 showed that `retrieve` still returns an archived project with `archived_at` set, so a successful `project archive` reports success. The hosted `project list` leaves archived projects out, so it cannot serve as a fallback proof.

The other project fields, such as `timezone`, `network` and `project_lead`, and the other hosted feature switches (`workitem_types`, `epics`, `parallel_cycles`, `project_updates` and `workflows`) have no verb. They stay available through `raw` `update` and `update_features`, but only while the owner's switch is on, because they change shared project configuration in the same way as the verbs. One `raw` call must not mix those fields with the ones a verb covers. `raw` refuses such a call and asks you to separate them. `raw` never changes `description_html`, which goes through `project update` as Markdown, or `identifier`, which stays fixed after creation.

### Intake

The `intake` tool covers the project's Intake queue, which holds requests that nobody has approved yet.

`intake list` takes the optional `status`, `per_page`, `cursor` and `complete` arguments. It returns lean rows with `id` (the Intake record), `issue` (the work item), `sequence_id`, `name`, `status` as a word, `priority` and, when set, `snoozed_till` and `duplicate_to`. The status is always one of `pending`, `declined`, `snoozed`, `accepted` or `duplicate`, and the facade never shows or accepts the hosted numbers. The hosted list has no status filter, so a call with `status` or `complete` set follows every cursor to the end before it answers.

`intake show` takes `ref`, a task identifier such as `PTC-12` or a work item UUID in the configured project. It returns the same fields plus the body as Markdown. Hosted Intake calls need the work item's `issue` value and not the record's own `id`. The facade handles that, so agents pass the same reference they use for tasks.

`intake add` takes `name`, `priority` (`urgent`, `high`, `medium` or `low`), `markdown` in the task description layout and the optional `force`. Before it writes, the facade checks that Intake is enabled for the project. It then looks for the name among the project's tasks, using the task search, and among the project's pending Intake items. A task or an Intake item matches when its name equals the new name after case and punctuation are ignored, or when one name contains the other and the shorter one has at least three words. The hosted task search is fuzzy, so the facade applies this rule to its results too and ignores a result that does not satisfy it. A match refuses the add and names the matching task or item, and nothing is written. Pass `force` as `true` only after you have checked that the request really differs. The add sends only `name`, `priority` and the HTML body. It never sends the hosted `source` or `source_email` fields, and it confirms that the stored name, priority, body and pending status match what was sent.

The four triage verbs are `intake accept`, `intake decline`, `intake snooze` (with `until` as `YYYY-MM-DD`, after today) and `intake duplicate` (with `of`, a task in the same project other than the item itself). They change a shared queue, so they work only while the owner's switch is on. The switch is `PLANE_AGENT_CONFIG_WRITES=true` in the project's ignored `config/local.env`, and only the owner sets it. The facade reads it from that file alone. No tool argument, no exported environment variable and no tracked file such as `config/defaults.env` can turn it on, and an argument that tries to is refused as an unsupported argument. [Configuration](configuration.md#the-owners-switch-for-agent-writes) explains the switch.

When the switch is off, the verb is refused before the facade opens a connection to Plane, with a message that names the switch. When it is on, the verb checks again that Intake is enabled, resolves its references inside the configured project only, reads the item, sends the change with the hosted numeric status and reads the item back. It succeeds only when the stored status is the wanted one. For `snooze` the stored date must match, and for `duplicate` the stored duplicate target must match. Otherwise it fails with a write-not-confirmed error that tells the caller to check the item before retrying. The check that Intake is enabled uses the hosted `project` `get_features` action, once for each session and project, and fails early with a clear message when the project has Intake turned off. `raw` refuses `intake` `list`, `retrieve`, `create`, `update` and `delete` and names the verb to use, so the switch, the destructive flag and the duplicate check cannot be bypassed.

`intake delete` takes `ref` and `destructive` set to the JSON boolean `true`. It is also a triage decision, so it needs both the owner's request and the owner's switch. Use it only when the owner asks for that exact removal. It refuses before any request to Plane, with the same `Destructive hosted action; pass destructive true only when asked` message that `raw` gives, unless `destructive` is `true`. It refuses with a message that names the switch while the switch is off. Otherwise it confirms that Intake is enabled, resolves `ref` to the work item, reads the item, sends the hosted `intake` `delete` action with the item's `issue` value as `workitem_id`, and reads the item again.

The result carries the item's `id`, `issue`, `sequence_id` and `name`, an `outcome` of `deleted` or `already absent`, and a `verified` sentence. The sentence says the follow-up read no longer finds the item, or that Plane answered it with HTTP 403, which the transport already treats as confirmation. An item that is already absent is left unchanged, nothing is deleted, and the sentence says that nothing was sent. Pass the work item UUID to check an item that may already be gone, because nobody has confirmed against Plane whether a task identifier still resolves after the Intake item is deleted. If the item is still found after the delete, the call fails. The connection's own confirming read reports that the delete was not confirmed and the object still exists. The verb's follow-up read reports a write-not-confirmed error if that read were ever skipped. In both cases the caller must check the item before retrying.

`intake` is a tool of its own, not a set of actions on `task`. The compact `tools/list` response, measured with `measure.facade_listing` and `result_bytes`, was 4,614 bytes for six tools. With the `intake` tool it is 5,341 bytes for seven, which is 727 bytes more: 463 for the description and 264 for the tool entry itself. The same text added to the `task` description under `intake_` action names would have made it 5,025 bytes, which is 316 bytes less. The project kept the separate tool, because the owner asked for one tool for each hosted area, the verbs keep the hosted names, and the saving is about 79 tokens for each session.

### Modules

`module list` and `module show` (which takes `module_id`) return each module's `id`, `name`, `description`, `status`, `start_date`, `target_date` and `lead`. Fields without a value are left out.

`module create` needs `name`, and `module update` needs `module_id` and at least one field to change. Both accept these fields. An update changes only the fields it names, and both check the module the server returns against the values they sent.

- `description`, as plain text.
- `status`, one of `backlog`, `planned`, `in-progress`, `paused`, `completed` or `cancelled`.
- `start_date` and `target_date`, as `YYYY-MM-DD`.
- `lead`, as a member UUID.
- `members`, as a list of member UUIDs.

`module add` and `module remove` take `module_id` and a non-empty `tasks` list of task references in the module's project. They read the module's work items first, send one write for the tasks whose membership must change, and read the work items again to confirm the change.

`module archive` and `module delete` take `module_id` and `destructive`, which must be the JSON boolean `true`. Use them only when the owner asks for that exact change. Without `destructive: true` each is refused before any hosted request. These Plane facts were verified live on 12 December 2026.

- Plane archives only a `completed` or `cancelled` module and answers any other with HTTP 400.
- After an archive, the hosted `module` `retrieve` action answers HTTP 404. `module show` then finds the module in the archived list, and `module list` with `archived` set to `true` lists it with `archived_at` set.

`module archive` therefore refuses an open module with a message that nothing changed, reports a hosted 400 as nothing changed, and confirms the archive from the archived list. It returns the `module` id, its `name`, a `status` of `archived` or `already archived`, and a `verified` sentence stating `archived_at`. A module that is already archived is left unchanged and nothing is sent. A module found in neither list is refused.

`module delete` refuses an archived module with a message that it must be unarchived first (with `module unarchive`), because the connection's own read before a delete would get HTTP 404 and refuse. It reports `already absent` only when the module is in neither the open nor the archived list, and it sends nothing in that case. Otherwise it sends one delete and confirms the module is in neither list. Deleting a module does not delete its work items, which stay in the project without the module link. If a follow-up read contradicts the change, the call fails and you must check the remote state.

`module list` takes `archived`, the JSON boolean `true`, to list the archived modules with `archived_at`, and `module show` falls back to the archived list for an archived module. `module unarchive` takes `module_id`. It changes shared configuration, so the facade refuses it unless the owner has set `PLANE_AGENT_CONFIG_WRITES=true`. It behaves like `task unarchive`: `already open` when the module is not archived, a refusal when the module is in neither list, and otherwise one unarchive that is confirmed from both lists.

### Lifecycle verbs

Lifecycle verbs accept `if_unchanged_since` to detect a changed task snapshot. The verbs take these arguments.

- `pause` needs `done`, `remaining` and `next_step` strings.
- `block` needs a `question` and an `options` list.
- `start`, `unblock` and `finish` also accept an optional `comment`, written in Markdown. The facade posts it once, after the state change is confirmed, and refuses a blank comment before any write.
- `keep_active`, the `done` argument of `finish` and the `apply` argument of `relation plan` take JSON booleans. `finish` also accepts `done` as the string `true` or `false` in any letter case and refuses any other string.
- `finish` also accepts `release`, a reference to the task for the next release or deployment, which it links as blocked by the finished task. `release` needs `done`.

When `finish` is given `done`, `release` and `comment` together, it writes in a fixed order. The release link comes first, then the state change, then the comment. The comment therefore never describes a change that did not happen, and a rerun after a failure completes the remaining steps. The core validates JSON types before a write.

Each lifecycle verb returns the fields it has confirmed in Plane, so the result is itself the verification and no read is needed afterwards. Every result has `task` (the reference exactly as given), `id` (the task's UUID) and `outcome`. The outcome is `started`, `paused`, `blocked`, `unblocked` or `finished`, or `unchanged` when the task already matched and nothing was written. The other fields depend on the verb, and an unchanged result reports the same fields with their current values. A state is given as its `name` and `group`, or as its `id` in the rare case that the session does not know the name.

| Verb | Fields |
| --- | --- |
| `start` | `state` and `start_date` |
| `pause` | `state`, and `comment_posted`, which is false when the same progress comment was already there |
| `block` | `awaiting_decision` (always true), `comment_posted`, and `state` unless `keep_active` is true |
| `unblock` | `awaiting_decision` (always false) |
| `finish` | `target_date`, `previous_target_date` when the task already had a target date, `state` when `done` is true, and `release` (the release task and the task it is now blocked by) when `release` is given |

When a comment was given, the result of `start`, `unblock` or `finish` also has `comment_posted` (false when the identical comment was already there) and `comment_id`. If the change succeeded but the comment failed, the call still returns normally, with `comment_posted` false and a `comment_error` message in place of `comment_id`. The task has then already changed, so the agent must not repeat the change. Calling the same verb again with the same `comment` posts only the missing comment. A finish with evidence therefore takes one call and needs no read.

Building these results makes no extra request to Plane. The values come from the reads and writes the verb already makes, and state names come from the session's cached state list.

### Project states and labels

The read verbs `task state_show` and `task label_show` return one state or label. `state_show` takes `state`, a name (compared without regard to case) or a UUID of this project. `label_show` takes `label`, an exact name or a UUID. Each resolves the name through the session's name cache, reads the object with one hosted `retrieve`, and returns its `id` plus the `name`, `color`, `group`, `description` or `parent` that hold a value. An unknown or ambiguous name fails with a message that lists the project's candidates, before any `retrieve`. They are reads, so the owner's switch does not apply to them, and `raw` refuses the hosted `state` and `label` `retrieve` actions and names these verbs.

`task label_tasks` lists the tasks that carry one label. It takes `label`, an exact name or a UUID, resolved as `label_show` resolves it, together with `fields`, `per_page`, `cursor` and `complete` as in `task list`. After the label is found it makes one hosted `workitem` `list` request whose PQL filter is `label = "<label UUID>"`, so a label that does not exist fails before any task is listed. The result has the same shape as `task list`. It is a read, so the owner's switch does not apply. For any other filter, use `task list` with `pql`.

`task types` lists the project's work item types as `id`, `name`, `is_active` and, when one is set, `description`. It follows every page, so a project with no work item types returns an empty list. `task history` lists one task's change history. It takes `ref`, a task UUID or identifier such as `ABC-12`, together with `per_page`, `cursor` and `complete` as in `task list`, and returns the same paged shape. Each row has `id`, `created_at`, `verb` and `comment`, plus `field`, `old_value` and `new_value` when the change touched a field, and `actor`, which is the member's name when the project's members include them and their UUID otherwise. `task pql` returns the hosted PQL syntax reference as `detail` and `reference`. It takes `detail`, either `brief` for the quick reference, which is the default, or `full`. The reference is long, so ask for `full` only when the brief one is not enough. All three are reads, so the owner's switch does not apply. `raw` still serves the hosted `workitem_type` and `workitem_activity` actions for the fields these verbs leave out.

The configuration verbs `task state_create`, `task state_update`, `task label_create` and `task label_update` create and change the project's states and labels. `task state_delete` and `task label_delete` delete them. Everyone on the project shares these objects, and the lifecycle verbs depend on them. `start`, `pause` and `finish` look for the states In Progress, Backlog and Done inside their groups, and `block` uses the label `awaiting-decision`.

The verbs therefore use the same owner's switch as Intake triage, `PLANE_AGENT_CONFIG_WRITES=true` in the project's ignored `config/local.env`. Only the owner sets it, and no tool argument, exported environment variable or tracked file can turn it on. With the switch off, each verb is refused before the facade opens a connection, with a message that names the switch, and the session refuses again as a backstop.

- `state_create` takes `name`, `color` (a hex code such as `#EF4444`), `group` (`backlog`, `unstarted`, `started`, `completed` or `cancelled`) and an optional `description`.
- `state_update` takes `state`, a name or UUID in this project, and at least one of `name`, `color`, `group` and `description`.
- `label_create` takes `name` and the optional `color`, `description` and `parent`.
- `label_update` takes `label`, an exact name or UUID, and at least one of `name`, `color`, `description` and `parent`.

A parent is another label of the project, given by exact name or UUID, and a label cannot become its own ancestor. An update sends only the fields it names. Fields such as `sequence`, `default` and the external identifiers have no verb, and the owner changes them in Plane itself.

Before any write, the verbs read the project's current states and labels and refuse a name that would make lifecycle resolution ambiguous.

- A state is refused when another state already has the same name, ignoring case, in any group.
- A state is refused when it takes the name In Progress, Backlog or Done in a group other than the one the lifecycle verbs look in.
- A state is refused when the change would leave the lifecycle verbs unable to choose exactly one state for In Progress, Backlog or Done, as when a second state joins a group whose only state has a different name.
- A label is refused when another label already has the same name ignoring case, and when its name differs from `awaiting-decision` only by case.

When a change touches the state that one of the lifecycle verbs currently resolves, or renames the `awaiting-decision` label, the result carries a `warnings` list that names the verb affected. Each write is then verified. The hosted response is used when it names the object and every changed field, and otherwise one hosted `retrieve` decides. A write succeeds only when every changed field matches what was sent, with the colour compared without regard to case. A write that the host did not store fails with a write-not-confirmed error that tells the caller to read the object before retrying. After a successful write, the verbs drop the cached states and labels from the shared name resolver, so the lifecycle and read verbs of the same session load a fresh copy and see the change. The results hold the object's `id`, `name`, `color`, `description`, `group` or `parent` where it has them, and `warnings`. `raw` refuses `state` and `label` `create`, `update` and `delete` and names the verb to use, so the switch cannot be bypassed.

`state_delete` takes `state`, a name or UUID, and `label_delete` takes `label`, an exact name or UUID. Each also needs `destructive` set to `true`, which the caller passes only when the owner asked for that exact deletion. Without it the verb is refused with `Destructive hosted action; pass destructive true only when asked`, and with the owner's switch off it is refused with a message that names the switch. Both refusals happen before any request to Plane.

Deleting also refuses some objects after the verb reads the catalogue, and the message says that nothing changed.

- `state_delete` refuses the state that `start`, `pause` or `finish` resolves for In Progress, Backlog or Done, including the only state of one of those groups, and any deletion that would leave one of them unresolvable.
- It then counts the project's work items in the state with the hosted `workitem` `count` action and a `state` filter, and refuses a state that still holds any, naming how many it holds. If the count cannot be read it refuses rather than guess.
- `label_delete` refuses `awaiting-decision`, whatever the case of the name given, because `block` and `unblock` use it.

A hosted refusal, such as an HTTP 400, is reported with the statement that nothing was changed on the remote. A state or label that the catalogue does not list is already absent, and then no delete request is sent. Otherwise the verb sends the hosted `delete` action once and reads the project's state or label catalogue again. The result holds the `id` and `name`, a `status` of `deleted` or `already absent`, and a `verified` sentence that states the follow-up read no longer lists it. If the catalogue still lists the object, the call fails with a write-not-confirmed error. Nobody has confirmed live what Plane does when you delete the project's default state or a label that has child labels, so treat any refusal as a sign that nothing changed.

The four write verbs are actions on the `task` tool, not new tools. The compact `tools/list` response, measured with `measure.facade_listing` and `result_bytes`, was 5,427 bytes for seven tools before these verbs. Adding the four actions to the `task` description made it 5,838 bytes, which is 411 bytes more. A single new `config` tool would have made it 6,105 bytes (678 more), and separate `state` and `label` tools about 6,441 bytes (about 1,014 more). The project kept the actions on `task`, which is the smallest of the three and keeps the existing `task states` and `task labels` reads beside the writes.

### The raw tool

`raw` takes separate `tool`, `action` and `arguments` values, and optionally `project`, `destructive` and `full`. For a hosted tool without an action parameter, use `action` equal to `read`. The hosted schema determines the available tools, actions and argument types.

`raw` refuses updates that a verb covers and returns the corresponding verb name. It points a relation delete to `relation delete`, a comment read to `comment show`, a comment update to `comment update` and a comment delete to `comment delete`. Raw-only task, Page or module metadata updates remain available. Archived task and module lists and unarchiving are covered by `task archived`, `module list` with `archived`, `task unarchive` and `module unarchive`. A mixture of covered and raw-only changes needs separate calls. Sparse fields are required for supported work-item reads and for module and cycle `list_workitems`. Page and project reads use their own action contracts.

Like the verbs, `raw` works in the configured project. A `project_id` in `arguments` that names a different project is refused before any hosted call, unless the separate `project` value names that same project. When the hosted description of the action lists `project_id`, required or optional, and the call leaves it out, `raw` adds the configured project (or the project named by `project`) before it sends the call. Some actions otherwise look the object up in the workspace and answer with a 404 for a project Page. An action whose description does not list `project_id` is sent unchanged, so workspace-level calls stay possible through such actions.

`raw` refuses a call unless `destructive` is `true` when it would remove, hide, detach or replace stored data. That covers these cases.

- Hosted actions and tools whose names contain `archive`, `unarchive`, `delete`, `remove`, `destroy`, `detach` or `unlink`.
- Any argument whose name contains one of those words or `unassign`, `unsubscribe` or `clear` with a non-empty value, such as `remove_ids`, `remove_user_id`, `remove_label_id`, `detach_ids` or `unlink_ids`, and the `archive` and `archive_pages` arguments with any value.
- An `update` or `set` action that carries a list value, or one of the fields `labels`, `assignees`, `members`, `project_ids`, `link_ids`, `widget_ids` or `row_ids`, because the hosted service replaces the whole stored set with what is sent. Use the additive actions such as `manage_label` with `add_label_id` instead.
- An `update` or `set` action with a `null` field at any depth, because that clears the stored value, as in `parent`, `lead`, `start_date` or `target_date`. The refusal names the field, and project policy keeps planned dates unless the owner changes them.

In addition, `raw` refuses actions whose names contain `transfer`, such as `transfer_workitems`, actions that change a role, such as `change_project_role` and `change_workspace_role`, and `set_value`, which overwrites a custom property's stored value. They move data, change member access or overwrite data. Ordinary updates that send values for scalar fields still work without the flag. The refusal names the action, argument or field. Agents pass `destructive` only when the owner asked for that exact change.

Two `raw` results are trimmed, and `full` set to `true` turns both off.

- A Page `create` or `update` returns the Page's `id`, `name`, `access` and `updated_at`, plus `body_length` (the length of the stored `description_html`) and `body_sha256` (the first 16 hexadecimal characters of its SHA-256 digest) as a short check that the body was stored. It does not return the body in five encodings, which is about 4,700 characters for a small Page.
- A hosted result that carries a `pql_reference`, which is how a rejected PQL query answers, comes back with its `error` and `failed_pql` values and a `hint` that names `task pql`, without the reference itself. `task list` and `task count` apply the same trimming.

The facade sends every result as compact JSON without indentation, which saves tokens. `raw` returns the hosted object otherwise.

## Write verification

An agent never reads a task, Page, comment, relation, module, state, label or Intake item again after a facade write. The facade performs the check itself, following [decision 0007](decisions/0007-local-mcp-facade.md) and [decision 0009](decisions/0009-settle-uncertain-writes-by-reading-back.md).

When the hosted create or update response returns the stored object and that object carries every value that was sent, the response is the verification and the facade makes no further read. When the hosted call returns nothing, returns an object that omits a sent field or holds null for it, or fails with an uncertain outcome, the facade makes one read limited to the changed fields and compares the stored values with the values it sent. Bodies are compared as parsed elements and text, never as bytes, because Plane rewrites HTML when it saves. The facade reports a write that the stored state does not confirm as a read-back error, never as a success. Each write returns only the object's identity and the fields it confirmed, so a response is both the proof and a lean result.

The table lists every facade write and how its response is verified. "Response" means the hosted response is the proof when it holds every sent value, and one sparse read decides when it does not. "Read" means the hosted action returns nothing useful, so the facade always makes one read after it. "Absence" means a delete or archive that a follow-up read or listing confirms by no longer showing the object, or by showing it archived.

| Verb | Verification | What the result returns |
| --- | --- | --- |
| `task create` | Response for the created task, then one read for each label, assignee, module, relation or start step that follows it, because those hosted actions return no stored object | Identity and the stored fields |
| `task update` with fields | Response, else one sparse read of the written fields | Identity and the written fields |
| `task update` with a parent | Response, else one read of the parent | Identity and the parent |
| `task update` with labels or assignees | Read, because `manage_label` and `manage_assignee` return nothing | Identity and the stored set |
| `task update` combining changes | Response when only fields and parent changed, otherwise one read of all written fields | Identity and the written fields |
| `task update` with a section | Response, compared as parsed elements and text | Identity and the section check |
| `task start`, `pause`, `block`, `unblock`, `finish` | Response, else one sparse read of the written fields; the label write is read | The stored fields it confirmed |
| `task repair` | Response compared as parsed elements | Identity and what was repaired |
| `task state_create`, `state_update`, `label_create`, `label_update` | Response, else one retrieve | The stored configuration fields |
| `task archive`, `task delete`, `state_delete`, `label_delete` | Absence, from the archived listing or a follow-up read | Status and what the read showed |
| `project create`, `update`, `update_features`, `archive`, `unarchive` | Response, else one retrieve (`get_features` for features); a create response with no id is a read-back error | The stored project fields |
| `comment add` | Response, else one retrieve by the returned comment id; a response with no id is a read-back error because there is nothing to look up | Comment identity and creation time |
| `comment update` | Response, else one retrieve by the comment id; a body that differs from the one sent is a read-back error | Comment identity and update time |
| `comment delete` | Absence, from the comment list | Status and what the read showed |
| `relation add`, `relation plan` | Read of the relation list after the write, because the hosted relation create response does not carry the stored relations | The stored relations |
| `relation delete` | Absence, from the relation list | Status per relation |
| `page create` | Response, else one retrieve by the returned Page id, compared as parsed elements and text; a response with no id is a read-back error | Page identity, name and access |
| `page patch` | Response, else one retrieve, compared as parsed elements and text across the whole Page | Page identity and byte sizes |
| `page link`, `page unlink` | Read of the task's attached Pages | Page identity and whether it changed |
| `page archive`, `page delete` | Absence or `archived_at`, from a follow-up Page read | Status and what the read showed |
| `module create`, `module update` | Response, else one sparse retrieve that must return the same module id | The stored module fields |
| `module add`, `module remove` | Read of the module's work items, because `manage_workitems` returns nothing | Module and the changed tasks |
| `module archive`, `module delete` | Absence or `archived_at`, from the archived and open lists | Status and what the read showed |
| `intake add` | Response, else one retrieve | The stored item |
| `intake accept`, `decline`, `snooze`, `duplicate` | Response, else one retrieve | The stored item |
| `intake delete` | Absence, from a follow-up read | Status and what the read showed |

### Verification of raw writes

`raw` applies the same rule to a `create` or `update` action when the hosted tool also documents a `retrieve` action in its `Actions:` description. Examples are `workitem` `update`, `module` `create` and `update`, `cycle` `create` and `update`, `page` `update` and `workitem_comment` `update`. The facade reads the identity arguments from that documented retrieve, so no list of tools has to be kept in step with the host. It checks the response against the values in the request, using parsed elements and text for `*_html` fields and the day alone for dates. When the response does not carry every sent value, it makes one retrieve limited to the sent fields, and it returns the object's identity and the confirmed fields. A create is looked up by the id it returned. A create whose response has no id, and a stored value that differs from the request, are read-back errors and never successes. `full` set to `true` still verifies the write and returns the hosted answer unchanged. A `page` write keeps the identity and body check described for `page create` and `page patch`.

The facade can derive the identity only in two cases. For a create, exactly one `*_id` argument other than `project_id` must be missing from the request, and that one is the object to look up. For an update, the object's own `<tool>_id` must be present in the request.

Every other `raw` write is unverified, and the facade returns the hosted answer as the hosted tool gave it. That covers the following.

- Actions other than `create` and `update`, such as the `manage_label`, `manage_assignee` and `manage_workitems` actions. They return nothing and have no single retrieve counterpart.
- Every tool whose description documents no `retrieve`, such as the `worklog` tool.
- A `create` or `update` whose identity the facade cannot match to a retrieve under the rules above.

Prefer a verb where one exists, because a verb always verifies.

## Markdown at the boundary

The facade shows an agent Markdown, not HTML. The one exception is an element that Markdown cannot represent: it stays as HTML, and a notice at the end of the text names it. The hosted Plane server stores and returns every body as HTML, so the facade converts at its edge in both directions, and the rule includes `raw`. Bodies are Markdown both ways.

For a request, `raw` treats every argument whose name ends in `_html`, at any depth, as Markdown. It converts the value to compact HTML with the same converter that the task, Page and comment verbs use, and it sends the result. A value that already looks like HTML is refused before any hosted write, so nothing is converted twice. A value looks like HTML when it contains a tag such as `<p>`, `<div>` or `<br>` outside a code span or code fence. The fixed message is `A *_html argument must be Markdown, not HTML; the facade converts it for Plane`. Markdown constructs outside the shared subset are refused as they are for the verbs. Updates and creations that a verb covers are still refused in favour of the verb, so the `*_html` conversion matters for hosted tools without a verb.

For a result, `raw` recursively replaces every `*_html` field with a Markdown field of the same base name, so `description_html` becomes `description` and `comment_html` becomes `comment`. A hosted field that already had the base name, such as the legacy document copy of a Page body, is replaced by the Markdown. Unless `full` is `true`, `raw` leaves out the redundant copies of the same body (`description_stripped`, `description_binary`, `description_json` and the matching `comment` copies). A Page `create` or `update` keeps the lean shape with `body_length` and `body_sha256` and carries no body at all.

With `full` set to `true`, `raw` still converts the HTML fields, because the owner's rule is that agents work in Markdown. It keeps every other hosted field unchanged, including those body copies and a Page write's complete result. The facade verbs read the hosted HTML internally to check what they wrote and return only Markdown. A test runs recorded hosted results for work items, comments, Pages and Intake items through the verbs and `raw`, and asserts that no result contains an `_html` field or a tag.

## Benchmark results

The [benchmarks page](benchmarks.md) collects the published measurements and explains how to read them. The figures below stay as they were published, with the date and revision of each run.

### Tool listing size

A read-only comparison on 12 December 2026 used revision `fbe74d1` (release 0.24.0). The measurement compared Plane Cloud's live `tools/list` result with the same listing from the seven-tool facade, built locally.

| Tool listing | Compact JSON bytes |
| --- | ---: |
| Direct Plane Cloud MCP | 73,679 |
| Local facade at `fbe74d1` | 7,048 |
| Local facade with the `help` action (PTC-388) | 3,188 |
| Reduction at `fbe74d1` | 90.4% |
| Reduction with the `help` action | 95.7% |

The row for the facade with the `help` action was measured offline with `measure.facade_listing` and `result_bytes` after PTC-388 moved each action's arguments out of the listing. The hosted figure is still the one from revision `fbe74d1`. That smaller listing has a cost of its own. An agent that does not yet know an action's arguments makes one `help` call first, which is one more turn. The help for one action is between 118 and 564 bytes, and `task` help for every action is 4,707 bytes. An agent that asks only for the actions it uses therefore still sends and receives far less than the full listing used to cost.

The measurement counts decoded results serialised as compact UTF-8 JSON and excludes transport envelopes. A client that loads only the schemas it uses sees a different impact on its model context. In the same measurement, a fixed example task-create request was 323 bytes direct and 236 bytes through the facade, a 26.9% reduction. The example sized the requests without creating a task. The [read-only measurement method](cli.md#measurement) describes the command.

### Workflow token estimates

The repeatable write benchmark ran once against Plane Cloud on 12 December 2026 with the six-tool facade. It covered 22 scenarios, including task reads and edits, lifecycle changes, Page edits, module changes and an invalid PQL query. The expert direct profile used sparse fields where available, resolved identifiers in setup and skipped rereads after writes. The typical direct profile fetched full results and performed lookups and verification during the scenario.

| Path | Agent-facing calls | Turns | Estimated request + response tokens |
| --- | ---: | ---: | ---: |
| Local facade | 22 | 22 | 1,992 |
| Direct hosted MCP, expert | 28 | 28 | 37,302 |
| Direct hosted MCP, typical | 65 | 61 | 75,773 |

The figures use bytes divided by four. The totals exclude setup, tool definitions, skill text and conversation context re-sent on later turns. Calls count requests from the benchmark driver to its MCP endpoint. A single facade call may send several requests to Plane.

Editing a section of a roughly 6 KB Page used 81 estimated tokens through the facade, 22,741 with the direct expert profile and 34,218 with the direct typical profile. Adding a task to a module cost the direct expert profile 53 estimated tokens and the facade 69. Individual facade calls in this run took roughly 2 to 12 seconds, while direct calls generally took 1 to 2 seconds with occasional rate-budget delays. The harness paced calls and ran each scenario once, so these figures describe this run. The [benchmark command, profiles and safety requirements](cli.md#write-benchmark) are in the CLI documentation, and the [benchmark method](benchmark-method.md) explains how to repeat the run.

## Connection and recovery

The facade opens its first hosted connection on demand. A dedicated task owns that connection and serialises complete operations, including writes followed by required verification. If the owning task ends while requests are still queued, a request that was never sent fails with a message saying that nothing changed and that it can be repeated. Only the request that was in flight reports that its remote outcome must be checked. Each request reads the local configuration once and hands that reading to the connection owner.

One shared name resolver serves both the read and the lifecycle verbs for that connection. It caches each project's state, label and member lists until the connection closes. A name that the cache does not contain makes the resolver fetch the list again, so a state or label renamed in Plane is found without a restart, and the resolver always fetches a fresh list before a write. It resolves a state name inside the task's real project, matching without regard to case. It refuses an unknown name, an ambiguous name that lists its candidates, or a UUID from another project, in every case before any write. The `awaiting-decision` label is still matched exactly. A lifecycle verb chooses its state inside the matching state group first, so a same-named state in another group is never used.

A failed operation closes the connection and the next request creates another. The exception is a refusal that is a settled answer and not a transport problem: a usage error, a task-changed conflict, a failed readback, a definite HTTP 4xx refusal or a Plane rate limit. These keep the connection, so the next request skips the handshake and the one-second pacing wait. Keeping the connection after a rate limit also avoids spending more requests on a new handshake while the limit is still in force. A write's uncertain outcome requires checking the remote state before you retry it.

A rate limit reaches the agent as a tool error that says `Plane rate limit exceeded (HTTP 429)`, how many seconds to wait when Plane gives that number, and that a read can be repeated but a write needs a check of the remote state first. The facade does not retry a rate-limited request itself, apart from the two exceptions that [Pacing and rate limits](request-translation.md#pacing-and-rate-limits) describes.

A hosted delete answers with an empty body, so the facade confirms it with a read. For every tool that has a `retrieve` action, the facade first reads the object once, to prove that this key could read it, and only then sends the delete. If that first read is refused with HTTP 403 or 404, the delete is not sent, nothing changes on the remote, and the error says so. After an empty delete, Plane answers the confirming read with HTTP 404 or, for deleted work items, Intake items and Pages, often with HTTP 403 ("You don't have permission to view this page"). The facade accepts either as proof and returns `{"deleted": true}`. When the tool has no `retrieve` action, no confirming read is possible, and the result is `{"deleted": true, "confirmed": false}`. A confirming read that still returns the object is reported as "delete not confirmed", and any other failure stays uncertain. A 403 alone is never proof, because Plane also uses it for objects the key may not read, which is why the first read is required. The extra read costs one request from the shared budget.

### The rate budget

The toolchain keeps a local rate budget so that it waits before Plane refuses a request and not after. Plane Cloud allows 60 requests a minute for each API key and answers further requests with HTTP 429, but it sends no rate information on successful responses. The toolchain counts every hosted request, including the handshake and each call a verb makes, in a sliding one-minute window.

The budget defaults to 45 requests a minute. Set `PLANE_RATE_BUDGET` to a whole number from 1 to 60 to change it. A request that would exceed the budget waits until the window has room. The budget only delays a request before it is sent, so nothing is retried after an uncertain outcome.

The facade and the CLI processes on the same machine share the count through a small state file at `${XDG_CACHE_HOME:-~/.cache}/plane-toolchain/rate-<hash>.json`. The file holds only call timestamps, an optional blocked-until time and a one-way hash of the workspace slug in its name. It never holds credentials or remote data. Where file locking is unavailable, such as on Windows, or the cache directory cannot be used, each process counts on its own and prints a one-line warning to standard error. When Plane still answers HTTP 429 with a `Retry-After` value, the shared window is marked exhausted until that time, so every local process waits. The counter cannot see calls from other machines or from other clients that share the key. The HTTP 429 reporting described above handles those.

A facade result gains a short `rate` note only when the budget delayed the call or fewer than 10 requests remain in the window, so ordinary responses cost no extra tokens. The note is `{"used": <requests counted in the window>, "budget": <budget>, "waited": <whole seconds spent waiting>}`. The facade adds it only to results that are JSON objects, as an extra `rate` key. Lists and plain-text results keep their exact shape and never carry the note, even when a delay happened. The CLI never prints a rate note.

Every request checks the local enable switch. Disabling an already-running facade closes its hosted connection and returns `Plane integration disabled`. Re-enabling it permits the next call to connect. Changed local configuration also selects a fresh connection. Restart the client to supply changed inherited environment values. Credentials remain in the launching process environment, including across reconnects.

## Starting the facade directly

The supported way to start the facade is `templates/project/plane.sh mcp`, or `.plane/plane.sh mcp` in an installed project. The launcher finds the toolchain, reads the project configuration and exports `PLANE_PROJECT` from `config/local.env` when it is not already exported. It supplies `PLANE_API_KEY` from the environment or sops and runs `uv run --locked python -m plane_toolchain.facade`. Running that module yourself, for example from a benchmark harness, also works when the environment already holds the project settings (`PLANE_WORKSPACE` and `PLANE_PROJECT`) and `PLANE_API_KEY`. If the switch is enabled and those settings are missing or invalid, the facade exits at start-up with exit code 1 and a message that names the problem and points to the launcher. It does not fail every later call with a generic error.

The facade refuses an enabled `PLANE_MCP_URL` that is not the Plane Cloud endpoint, unless the host is `localhost`, `127.0.0.1` or `::1`. The error is `Facade requires the hosted Plane API-key endpoint`. The CLI accepts other HTTPS endpoints. [Configuration](configuration.md#the-endpoint) describes the endpoint.

When the switch is enabled, the facade requires `PLANE_PROJECT` in its own process environment. A value that only appears in a `config/local.env` file does not count, and an empty value counts as missing. Without it, the facade refuses to start with `PLANE_PROJECT must be set in the facade's environment`, and a request made after the variable has gone is refused before anything is sent to Plane. This rule stops a facade that was started without the launcher from working silently in whichever project the toolchain checkout's own configuration names. A disabled facade still starts without a project. With `PLANE_PROJECT` set, a call that names its own `project` still works in that other project.

An installed project whose `.plane/plane.sh` predates this rule (v0.15.0 or earlier) does not export the variable, but it does export `PLANE_CONFIG_ROOT`, which names the project's checkout. When `PLANE_PROJECT` is missing and `PLANE_CONFIG_ROOT` is set, the facade reads the project from that checkout's `config/local.env`, exactly as the current launcher does, so extracting a new release does not stop such a project from working. A start with neither variable still refuses. `doctor` still reports the earlier shim as outdated, so run `mise run owner:project:update -- /path/to/project` from the toolchain, or the release's `update.sh`, when it suits the project. See [Upgrade order](project-install.md#upgrade-order). The command-line interface is unchanged: it still reads `PLANE_PROJECT` from `config/local.env` and accepts `--project`.

When a request fails because the transport task was cancelled, the failure message ends with `(cause: ...)` and lists the exception class names that caused it, for example `(cause: CancelledError)`. Only class names appear, never message text, so credentials and remote content stay out of the message. Hosted rate limits and `-32603` server errors surface this way too, so check for them before you suspect the entry point.

## Contract check and registration

This command compares the hosted tool listing with the names and arguments that the core uses.

```sh
mise exec -- uv run --locked python -m plane_toolchain.facade --check-contract
```

The hosted description of each tool lists the arguments of every action, for example `retrieve (project_id, module_id)` or `create (project_id, name; optional description, ...)`. The check compares each contracted action with its own list, so it notices when one action stops accepting an argument that another action of the same tool still has. An action that the description does not list is compared with the tool's whole schema properties instead, which is a weaker check. A successful check prints a compact JSON status, and its `fallback` entry names every action that only had the weaker check. A missing tool, action or argument produces a non-zero exit status.

The same check also runs without any flag. Each time the facade starts a session it checks the contract once in the background, after the hosted connection is open, and writes a single warning to standard error if it finds drift. The warning never fails or delays a request, and nothing is checked when the project is disabled. This catches a hosted change on the next session, before a verb first fails, and it needs no scheduled job or extra credentials, because the facade already holds the connection. `--check-contract` stays the strict mode for upgrades and scripts, since it exits non-zero. The facade maps library errors to fixed messages, which keeps transport bodies and credentials out of logs.

[Configuration](configuration.md) describes client launch and environment injection. After a registration change, restart the client session. To roll back this repository's registration, restore the hosted HTTP entry at `https://mcp.plane.so/http/mcp` in `.mcp.json` and `.codex/config.toml`, then restart and sign in with OAuth.
