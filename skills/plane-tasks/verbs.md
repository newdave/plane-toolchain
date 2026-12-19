# Verbs
Call `help` for each action's arguments; in the shell, `bash .plane/plane.sh cli <group> <action> --help` lists them. This file lists ordinary actions and the rules that argument lists leave out. Other actions are in `removal.md`, `config.md` and `maintenance.md`.

## Tools
- `task`: show, list, count, search, projects, states, labels, label_tasks, members, me, create, update, start, pause, block, unblock, finish.
- `page`: list, show, create, patch, link, attached.
- `comment`: list, show, add, update.
- `relation`: list, add, plan.
- `module`: list, show, tasks, create, update, add, remove.
- `intake`: list, show, add.
- `project`: list, show, features, members.

## Reads
- Refs take a UUID or an identifier such as `ABC-12`. An optional `project` UUID selects another project.
- `task show` takes one `ref` or a list of up to 10, so read several tasks in one call. A list returns `{"tasks": [...]}` in order, with `{"ref", "error"}` for an invalid or missing ref, without failing the others.
- `task list`, `module tasks`, `comment list` and `intake list` return `results`, `total_count` and, only when another page exists, `next_cursor`; pass it as `cursor`, or pass `complete` for every row.
- Pass sparse `fields`, as a comma-separated string or a list. `description` returns the Markdown body, and `task show` with `section` returns one heading and its contents.
- Use `task count` with PQL, such as `stateGroup IN openStates()`, instead of listing and filtering. `task search` matches names only and returns a few results.
- A Page's Markdown is `body` in every page verb.

## Writes
- `task create` needs `name`, `priority` (`urgent`, `high`, `medium` or `low`, never `none`) and `markdown` in the layout from `layout.md`. Optional `state`, `labels`, `assignees` and `start` set them in the same call. `start` cannot be combined with `state`. `awaiting-decision` is refused as a label because `task block` owns it. If a later step fails, the error names the new task and the steps not attempted; read it before repeating anything.
- `task update` changes `name`, `state` and `priority` together, or replaces one Markdown `section`. It also takes `add_label`, `remove_label`, `assign`, `unassign` (a display name, an email address or `me`), and `parent` or `clear_parent`. Combine every change for one task in a single call; only a section replacement stands alone. If a write fails part way, the error names what was applied; read the task before retrying.
- A section replacement and `page patch` refuse with a conflict only when the body changes during the call. Reread an old copy first, and after a conflict.
- `page create` takes `task` to attach the new Page in the same call; a failed attachment is reported with the Page id, and `page link` retries it.
- `module add` and `module remove` change a module's task list.

## Fewer turns
- Send independent calls together in one turn, as every extra turn re-sends the conversation.
- Never read back after a facade write. The facade verifies every write itself and returns the identity and the stored values it confirmed, or fails with a read-back error. A `task create`, `task update`, `comment add`, `page create`, `page patch`, `module` and `intake` result is the verification, and so is a lifecycle result. Read again only after a write that failed or had an unknown outcome.
