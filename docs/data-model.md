# Plane data model

The toolchain reads and writes a fixed set of Plane objects, and each verb returns or accepts particular fields of them. This page describes tasks, states, labels, Pages, comments, relations, modules, Intake items, projects and members, then the description layout, the Markdown conversion, references and the files the toolchain keeps on disk. For the verbs themselves see [facade.md](facade.md) and [cli.md](cli.md).

The toolchain works in one configured project. A verb resolves names, such as a state or a label, inside that project.

## Tasks

A task is a Plane work item. Plane Cloud's own word is work item, and the toolchain says task throughout.

| Field | Meaning |
| --- | --- |
| `id` | The task UUID. |
| `identifier` | The project key and the sequence number, such as `ABC-12`. Search and relation rows carry it. |
| `name` | The title. |
| `state` | The state, returned as its name. |
| `priority` | `urgent`, `high`, `medium` or `low`. The CLI parser also lists `none`, but project rules forbid it on new tasks. |
| `labels` | A list of label names. |
| `assignees` | A list of member display names. |
| `parent` | The parent task. Set with `parent`, clear with `clear_parent true` on `task update`. |
| `start_date`, `target_date` | Planned dates. `task start` sets a missing or future start date to today and keeps an earlier one. `task finish` sets the target date to today and returns the old one as `previous_target_date`. The other lifecycle verbs leave both dates alone. |
| `description` | The body as Markdown. Plane stores it as `description_html`, and the toolchain accepts `description` as the name. |
| `updated_at` | The last change. It is the value you pass to `if_unchanged_since`. |

`task list` returns `name`, `state` and `priority` unless you pass `fields`. `task show` returns `id`, `name`, `state` and `priority` by default. Both take a comma-separated string or a list in `fields`. Naming `state`, `labels` or `assignees` makes the toolchain expand them to names. `task show` takes up to 10 references in one call and returns one entry per reference, with an `error` for a reference that fails. `task show` with `section` returns one heading's content of the description.

`task create` accepts `name`, `priority`, `markdown`, `module`, `dependencies`, `parent`, `state`, `labels`, `assignees` and `start`. `start true` applies the start rules and excludes `state`. `dependencies` are the tasks that block the new one. `task update` accepts `name`, `state`, `priority`, `add_label`, `remove_label`, `assign`, `unassign`, `parent`, `clear_parent`, and `section` with `markdown` to replace one description section.

The lifecycle verbs `start`, `pause`, `block`, `unblock` and `finish` return `task`, `id` and `outcome` with the fields they confirmed, such as `awaiting_decision` and `comment_posted`.

## States and labels

A state belongs to a group. The groups are `backlog`, `unstarted`, `started`, `completed` and `cancelled`. The lifecycle verbs resolve In Progress in `started`, Backlog in `backlog` and Done in `completed`.

| Object | Fields |
| --- | --- |
| State (`task states`, `task state_show`) | `id`, `name`, `group`, `color`, `description` |
| Label (`task labels`, `task label_show`) | `id`, `name`, `color`, `description`, `parent` |

`color` is `#RRGGBB`. `task states` lists `id`, `name` and `group`, and `task labels` lists only `id` and `name`. A label's `parent` makes it a child of another label. The write verbs for both are owner-gated, see [safety-model.md](safety-model.md#the-owners-switch).

## Pages

A Page is a project document. Planning narratives belong in Pages, never in task descriptions.

| Field | Meaning |
| --- | --- |
| `id`, `name` | The Page UUID and title. |
| `access` | The access value. `page create` defaults to 1. |
| `parent_id` | The parent Page. |
| `archived_at`, `updated_at` | Archive and change times. `page list` returns only the fields that hold a value. |
| `body` | The Markdown body, returned by `page show` together with `name`. |

`page create` takes `name`, `body`, `parent_id`, `access` and `task`. With `task` it attaches the new Page to that task in the same call. `page link` attaches an existing Page, `page attached` lists the Pages attached to a task as `id` and `name`, and `page unlink` detaches one. Attachment is a link between a Page and a task. `page patch` replaces one section or appends a new one and keeps the rest of the body.

## Comments

A comment row has `id`, `comment` (Markdown), `created_at` and `author`, where `author` is the commenter's display name. `comment add` takes `ref` and `body`. `comment update` takes `ref`, `comment_id` and `body`, and returns `id` and `updated_at` after checking the stored body. A comment that belongs to another task is reported as not found on the task you named.

## Relations

A relation links two tasks. `relation list` groups related tasks by relation type, each as `id`, `identifier` and `name`. `relation add` and `relation delete` take `ref`, `others` and `type`. The accepted types are:

| Type | Meaning |
| --- | --- |
| `blocked_by` | The task cannot proceed until the others are done. This is the default. |
| `blocking` | The task blocks the others. |
| `start_before`, `start_after` | Ordering of start dates. |
| `finish_before`, `finish_after` | Ordering of finish dates. |

A task cannot be related to itself. `relation plan` takes `pairs` of a blocked task and its blocker and shows the plan. It writes only with `apply true`, adds only `blocked_by` relations and refuses a cycle.

## Modules

A module groups tasks. A module row has `id`, `name`, `description`, `status`, `start_date`, `target_date` and `lead`. `module create` and `module update` accept those fields and `members`, a list of member ids. `task label_tasks` lists the tasks that carry one label in the same shape as `task list`. `module tasks` lists a module's tasks with the same fields as `task list`. `module add` and `module remove` take `module_id` and `tasks`. A module is always addressed by UUID.

## Intake

An Intake item is a proposed task in the project's inbox. Intake must be switched on in the project's features. A row has `id`, `issue`, `sequence_id`, `name`, `status`, `priority`, `snoozed_till` and `duplicate_to`, where `issue` is the UUID of the task the item becomes.

| Status word | Meaning |
| --- | --- |
| `pending` | Waiting for triage. |
| `declined` | Refused. |
| `snoozed` | Hidden until `snoozed_till`. |
| `accepted` | Turned into a task. |
| `duplicate` | Marked as a duplicate of `duplicate_to`. |

`intake add` takes `name`, `priority`, `markdown` and `force`. It checks existing tasks and pending items for the same topic first and refuses with the matches unless `force true`. `intake snooze` takes `until` as `YYYY-MM-DD`, and `intake duplicate` takes `of`. Triage and deletion are owner-gated.

## Projects and members

A project row has `id`, `name`, `identifier`, `description` and `archived_at`. `task projects` lists the workspace's projects as `id`, `identifier` and `name`. `project create` takes `name`, `identifier` and `description`. `project update` takes only `name` and `description`, so the identifier is not changed through the toolchain. `project update_features` takes `cycles`, `modules`, `views`, `pages` and `intakes`, each `true` or `false`.

`task members` returns each member as `id`, `name` and `role`. It never returns an email address, and a display name that looks like an address is replaced by the first name. `task me` returns the member that the API key belongs to.

## Task description layout

Every task description uses these `##` headings in this order. Context, Scope and Acceptance are required. The rest are optional.

| Heading | Required |
| --- | --- |
| `Context` | Yes |
| `Files` | No |
| `Scope` | Yes |
| `Preconditions` | No |
| `Acceptance` | Yes |
| `Dependencies` | No |
| `Notes` | No |

Scope and Acceptance must hold a list. The validator is `check_layout` in `markdown.py` with `task_body` in `write_commands.py`. It reports `Missing heading`, `Unknown heading`, `Duplicate heading`, `Headings are out of layout order` and `Scope requires a list` or `Acceptance requires a list` as a usage error before anything is sent. A section edit checks the headings that already exist but does not require the missing ones, and the new content may not hold a level-1 or level-2 heading. The toolchain warns when a description is over 1,500 bytes, because longer text belongs in a Page.

## Markdown conversion

Plane stores bodies as HTML and the toolchain converts both ways, so you send Markdown and receive Markdown. The one exception on a read is an element that Markdown cannot represent, which stays as HTML with a notice that names it.

On the way out, the facade renders CommonMark with tables and links for addresses that carry a scheme. Raw HTML is escaped, and a Markdown argument that contains HTML tags outside code is refused with `A *_html argument must be Markdown, not HTML; the facade converts it for Plane`. A construct that has no supported HTML form is refused with `Unsupported Markdown construct`.

On the way back, the supported elements are paragraphs, line breaks, headings, ordered and unordered lists, code and preformatted text, bold, italic, links and tables. Any other element is kept as HTML, and the result ends with a note such as `[HTML preserved for unsupported elements: div]`, listing the element names. The conversion drops one case from that rule: when the whole body is wrapped in a single `div` with no attributes, it removes the `div` and converts its children normally.

Empty list items are hidden and counted in a note, which `task repair` removes. The `*_stripped`, `*_binary` and `*_json` copies of a body that Plane returns are dropped, and `description_html` and `comment_html` come back as `description` and `comment`.

## References

A task reference is a UUID or an identifier such as `ABC-12`, matched case-insensitively and normalised to upper case. Anything else is refused with `Task must be a UUID or an identifier such as PTC-12`. Pages, comments and modules are addressed by UUID. States are addressed by name or UUID, labels by exact name or UUID, and members by name. A name that matches more than one object is refused and asks for the UUID.

## Local state

The toolchain keeps these files and no others.

| File | Holds |
| --- | --- |
| `.plane/install.json` | The install receipt: what the installer placed, the platform and the pending, updating or reverting flags. |
| `.plane/plane.sh` and `.plane/lib/` | The launcher and its helpers. |
| `config/local.env` | The non-secret values and the owner's switch, as literal `KEY=value` lines. Git ignores it. |
| `config/enable-backup.json` (`.plane/enable-backup.json` in an install that has not moved to `config/`, and `.agent-state/plane/enable-backup.json` in this repository's own checkout) | The value of `PLANE_ENABLED` before the first activation, so `disable` can restore it. |
| `${XDG_CACHE_HOME:-~/.cache}/plane-toolchain/rate-HASH.json` | The shared rate budget. `HASH` is a one-way hash of the workspace, and the file holds no secrets. |
| `plane-measure-RUN.json` and `plane-measure-RUN.runs.json` | The benchmark ledger and call record, in the system's temporary directory unless you pass `--ledger`. The call record holds project identifiers and object names, so treat it as private. |

The API key is never in this list. See [configuration.md](configuration.md) for where it comes from and [benchmark-method.md](benchmark-method.md) for the benchmark files.
