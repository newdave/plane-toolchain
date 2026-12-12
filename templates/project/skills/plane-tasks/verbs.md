# Verbs
`tools/list` names each tool's actions, and each tool's `help` action gives their arguments: call it with `arguments` set to `{"action": "<name>"}` for one action. In the shell, `bash .plane/plane.sh cli <group> <action> --help` lists the options. This file says what each tool covers and the rules that the argument lists leave out.

## Tools
- `task`: show, list, count, search, projects, states, labels, members, me, create, update, repair, archive, delete, start, pause, block, unblock, finish (archive and delete need `destructive` true, only when the owner asks; archive suits a completed or cancelled task and is the less destructive choice; start, unblock and finish take an optional Markdown `comment`), and the owner-gated state_create, state_update, state_delete, label_create, label_update and label_delete.
- `page`: list, show, create, patch, link, attached, archive, delete, unlink.
- `comment`: list (each row has only `id`, the Markdown `comment`, `created_at` and the author's display name in `author`), add, delete (needs `destructive` true, only when the owner asks).
- `relation`: list, add, plan, delete (needs `destructive` true, only when the owner asks).
- `module`: list, show, tasks, create, update, add, remove, archive, delete (the last two need `destructive` true, only when the owner asks).
- `intake`: list, show, add, and the owner-gated accept, decline, snooze, duplicate and delete (delete also needs `destructive` true, only when the owner asks). Read `intake.md` first.
- `raw`: one hosted action that has no verb.

## Reads
- Refs take a UUID or an identifier such as `ABC-12`. An optional `project` UUID selects another project; otherwise the configured project is used.
- `task show` takes one `ref` or a list of up to 10 refs, so read several tasks in one call instead of one call each. A list returns `{"tasks": [...]}` with one entry per ref in order: the task fields plus `ref`, or `{"ref", "error"}` for a ref that is malformed or not found, which does not fail the others. `fields` and `section` apply to every task.
- `task list`, `module tasks`, `comment list` and `intake list` return `results`, `total_count` and, only when another page exists, `next_cursor`; pass it as `cursor` for the next page, or use `complete` to get every row as a plain list.
- Pass sparse `fields`, either as a comma-separated string such as `name,priority` or as a list of strings. `task finish` takes `done` as `true` or `false`, a JSON boolean or the string. `task show` and `task list` return the Markdown body in `description` when `fields` names `description`, and `task show` with `section` returns one heading and its contents.
- A Page's Markdown is `body` in every page verb: `page create` and `page patch` take `body`, and `page show` returns it.
- Use `task count` with PQL, such as `stateGroup IN openStates()`, instead of listing and filtering locally. Lists keep pagination unless `complete` is true.
- `task search` finds tasks in the project by name. It returns only the first few matches and has no cursor.
- `task projects`, `task states`, `task labels` and `task members` list the names that other verbs accept, and `task me` returns your own member id and display name.
- `page attached` lists the Pages attached to a task, and `module tasks` lists a module's tasks.

## Writes
- `task create` needs `name`, `priority` and `markdown` in the layout from `layout.md`. Priority is `urgent`, `high`, `medium` or `low`, never `none`. It also takes optional `state` (a name), `labels` and `assignees` (lists of names) and `start` set to true, which sets them in the same call and shows the stored values. `start` follows the rules of `task start` and cannot be combined with `state`. `awaiting-decision` is refused as a label because `task block` owns it. Unknown names fail before the task is created. If a later step fails, the error gives the new task's id, the step whose outcome is unknown and the steps not attempted; read the task before repeating anything.
- `task update` changes `name`, `state` and `priority` together, or replaces one Markdown `section`. `state` is a state name or UUID; names resolve in the task's project.
- `task update` also takes `add_label` and `remove_label` with exact label names, `assign` and `unassign` with a display name, an email address or `me`, and `parent` or `clear_parent` set to true. Labels and assignees are added or removed without replacing the others.
- Combine every field, label, assignee and parent change for one task in a single `task update` call; only a section replacement stands alone. An unknown name changes nothing. If a write fails part of the way, the error names what was applied and what was not: read the task before you retry. The `awaiting-decision` label belongs to `task block` and `task unblock`.
- A `task update` section replacement and `page patch` read the body just before writing and refuse with a conflict when someone else changed it. Read the new body and redo your edit on top of it.
- `task archive` accepts only a task whose state is in the completed or cancelled group and confirms through the archived list; `task delete` refuses an archived task, which must be unarchived first. Both return what the follow-up read showed.
- `task repair` removes the empty bullets and paragraphs that Plane's editor can add to a task description, and the whitespace between blocks that causes them. Run it when a read reports hidden empty list items. With `all` (project) or `every_project` (workspace) it lists every damaged task, and repairs them only when `apply` is true.
- `page create` also takes `task` to attach the new Page to a task in the same call; a failed attachment is reported in the result with the Page id, and `page link` retries it.
- `module create` and `module update` check the stored module; `module add` and `module remove` change the module's task list. `module archive` (completed or cancelled modules only) and `module delete` (refused for an archived module, which must be unarchived first) need `destructive` true, only on the owner's request; deleting a module keeps its work items.

## Fewer turns
- Send independent calls together in one turn. Reads and writes that do not depend on each other, such as showing several tasks or creating unrelated tasks, belong in the same turn, because every extra turn re-sends the whole conversation. Send a call on its own only when it needs the result of an earlier one.
- Never read back after a facade write. The facade verifies every write itself and returns the identity and the stored values it confirmed, or fails with a read-back error. A `task create`, `task update`, `comment add`, `page create`, `page patch`, `module` and `intake` result is the verification, and so is a lifecycle result (`task start`, `pause`, `block`, `unblock` and `finish`). Do not call `task show` or any other read to check them. Read again only after a write that failed or reported an unknown outcome.
- Use one combined call where one is enough: `task create` with `state`, `labels`, `assignees` or `start`; a single `task update` for all field, label, assignee and parent changes; `page create` with `task`; `task show` with a list of up to 10 refs; and `task start`, `unblock` or `finish` with `comment`, and `finish` with `release`.

## The owner's switch
`task state_create`, `task state_update`, `task state_delete`, `task label_create`, `task label_update`, `task label_delete` and the Intake triage verbs, including `intake delete`, change configuration that the whole project shares, and the lifecycle verbs depend on the states and labels. They work only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in the ignored `config/local.env`. Only the owner sets the switch. Use these verbs only when the owner asked for that change. When one is refused, report the refusal to the owner. When a result carries `warnings`, pass them on, because they name a lifecycle verb that the change affects.

## raw
- `raw` takes `tool`, `action` and `arguments`. For a hosted tool without actions, `action` is `read`. Pass sparse fields where the action supports them.
- It refuses an action that a verb covers and names the verb to use, including state, label and Intake writes.
- It refuses a call that would remove, hide, detach or replace stored data, or clear a field with `null`, unless `destructive` is true. Pass `destructive` only when the owner asked for that exact change. To add one label or assignee, use an additive action such as `manage_label` instead of sending the whole set.
- Write Markdown in `*_html` arguments; results return those fields as Markdown, such as `description` and `comment`. `full` set to true returns the untrimmed hosted result.
- `raw` verifies every `create` and `update` whose hosted tool documents a `retrieve` action, such as `workitem`, `module`, `cycle`, `page` and `workitem_comment` updates, like a verb: the result holds the identity and the confirmed fields, and a value the read does not confirm is an error. Every other `raw` write, including `manage_label`, `manage_assignee` and `manage_workitems`, is unverified and returns the hosted answer, so read the result before relying on it.
