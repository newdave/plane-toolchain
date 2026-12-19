# Plane CLI

`plane` is the command-line interface to Plane Cloud. This page documents every command group, option, output shape and exit code for the people and scripts that run it. For the lookup tables see the [reference](reference.md). For the facade that agents use, see [facade tools](facade.md).

The CLI is a thin layer over the hosted Plane MCP server. Each command maps to existing MCP tools, and the CLI has no REST client of its own, so the server's permissions apply. You can list, count, create and update tasks, move them through their lifecycle and change their labels, assignees and parents. You can read and write comments, Pages, task relations, modules and Intake items, search tasks, and list the workspace's projects and the project's states, labels and members. While the owner allows it, you can change the project's states, labels and settings. The CLI also measures payload sizes. Reads return Markdown and only the fields you ask for, and you can write task bodies, task sections, comments and Pages as Markdown.

## Install and run

There is no install step beyond `mise run setup`. Run the CLI through mise:

```sh
mise run plane:cli -- task list
```
The same entry point is `python -m plane_toolchain.cli`, and arguments after `--` go to the CLI. No `plane` executable is installed on the path. In a project that has the launcher, `.plane/plane.sh cli ARGS` runs the same command and decrypts `PLANE_API_KEY` for you, as [project install](project-install.md) describes.

## Make a first read

These steps check the whole path from this checkout to Plane before you change anything.

1. Find the workspace slug and the UUID of the project you want to read.
2. Add `PLANE_WORKSPACE` and `PLANE_PROJECT` to the ignored `config/local.env`, one literal `KEY=value` per line. The default endpoint already points to Plane Cloud.
3. Supply `PLANE_API_KEY` in the environment, or keep it in `config/plane.enc.env` for sops to decrypt. Never put the key in `config/local.env`.
4. Turn the local switch on, check it, and ask for one task:

```sh
mise run plane:enable
mise run plane:status
sops exec-env config/plane.enc.env 'mise run plane:cli -- task list --per-page 1'
```
`plane:status` prints `enabled` when the switch is on. The list makes the first authenticated request. A JSON result with an empty list is a success for an empty project. Run `mise run plane:disable` to turn access off again.

## Configuration

The CLI reads `PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE`, `PLANE_PROJECT` and `PLANE_API_KEY`. [Configuration](configuration.md) explains each value and the files that supply it, and the [reference](reference.md#environment-variables) lists every variable with its default.

Exported values win. A non-secret value that is not exported falls back to the local configuration files, which [configuration](configuration.md#config-file-locations) lists in order. `PLANE_ENABLED` also falls back to the `plane:enable` switch.

The API key must be in the environment. The CLI never reads it from arguments or files and never prints it. The CLI itself does not decrypt `config/plane.enc.env`, although the `.plane/plane.sh cli` launcher in an installed project does. To keep the key out of argv, decrypt into the command's environment:

```sh
sops exec-env config/plane.enc.env 'mise run plane:cli -- task list'
```
Every command accepts `--project UUID` to override `PLANE_PROJECT`. It must be a UUID. A task identifier carries its own project, so if it names a different project than an explicit `--project`, the CLI exits 2.

## Task references

A task is a UUID or an identifier such as `PTC-12`. Identifiers are case-insensitive. Anything else is a usage error before any connection opens.

## Commands

### Read tasks

```sh
mise run plane:cli -- task list --per-page 20
mise run plane:cli -- task show PTC-12
mise run plane:cli -- task show PTC-12 PTC-13 PTC-14 --fields name,state
mise run plane:cli -- task me
```
`task show` takes one or more task references, up to 10 in one call. More than 10 is a usage error that exits 2 before any request is sent. With one reference the output is the task itself. With several, the output is a JSON object with a `tasks` list that holds one entry per reference, in the order given. A readable task appears as its fields plus a `ref` key that repeats the reference. A reference that is malformed or cannot be found appears as `{"ref": ..., "error": ...}` and does not stop the other references from being read. `--fields` and `--section` apply to every task in the list. The references are read one after another, so every request passes through the shared rate budget described below.

`task list` takes `--per-page` and `--cursor`, plus `--pql` and `--fields`. `--pql` is a server-side PQL filter such as `--pql 'priority = "high"'`, and UUID-backed fields need UUIDs. `--fields` is a comma-separated list such as `--fields id,sequence_id,name,state`. Reads default to `name,state,priority` and request expanded names for the selected state, labels and assignees. `task show` defaults to `id,name,state,priority`, accepts `--fields` too and resolves an identifier in one hosted call.

`--fields description` returns the task body as Markdown in a `description` field. `--section acceptance` returns only that heading and its contents. The command refuses `--section` together with `--fields`, so it never ignores `--fields` silently.

Lists request at most 100 rows and return pagination metadata. Pass `--all` to follow every page. `--all` and `--cursor` cannot be combined. `task count` accepts `--pql` and `--group-by` without retrieving task bodies. When the count is zero, `task count` makes one minimal project-scoped list read, because the hosted count returns zero for a project the API key cannot see. An inaccessible project then fails with the access error below, so you never see a false zero.

When the hosted service rejects a PQL query, `task list` and `task count` print the error, the failed query and a short hint that names `task pql`. The hosted error carries the whole PQL reference, about 9,000 characters, and the CLI leaves it out. Run `task pql` to read the syntax reference on purpose.

`task me` prints the authenticated member's `id` and `display_name` from the hosted `member me` action. It never prints the email address.

### Change tasks

```sh
mise run plane:cli -- task update PTC-12 --priority high --name "New title"
mise run plane:cli -- task update PTC-12 --state Backlog
mise run plane:cli -- task update PTC-12 --file description.html
mise run plane:cli -- task update PTC-12 --add-label backend
mise run plane:cli -- task update PTC-12 --remove-label backend
mise run plane:cli -- task update PTC-12 --assign me
mise run plane:cli -- task update PTC-12 --unassign "Ada Example"
mise run plane:cli -- task update PTC-12 --parent PTC-3
mise run plane:cli -- task update PTC-12 --clear-parent
mise run plane:cli -- task update PTC-12 --state "In Progress" --add-label backend --assign me
```
`task update` needs at least one change. It takes `--name`, `--state` (a state name or a state UUID), `--priority` (`urgent`, `high`, `medium`, `low` or `none`) and a body from `--html` or `--file`. `--md` and `--md-file` work only together with `--section`, as described under [Markdown writes](#markdown-writes).

When the call changes only fields (name, state, priority or a body), it prints the task's `id` and the fields it changed, with a body as Markdown. It does not print the whole stored task. A state name is matched without regard to case against the states of the task's own project, which the command reads fresh before it writes. A UUID must belong to that project. An unknown name, an ambiguous name or a UUID from another project exits 2 before any write, and the message lists the project's states or the candidates. The lifecycle commands choose their state inside the matching state group first, so a state with the same name in another group is never used.

`--priority none` only clears a priority that is already set. Agents never use it to give a new task a priority, because every task needs one of `urgent`, `high`, `medium` or `low`.

#### Labels

`--add-label NAME` and `--remove-label NAME` change one label of a task by its exact name, which the command resolves fresh against the labels of the task's own project before it writes. The two options cannot name the same label, and neither accepts `awaiting-decision`, which only `task block` and `task unblock` change. A label change cannot be combined with a body or a `--section`.

The change goes through the hosted `manage_label` action, which adds or removes only the label you name, so Plane never replaces the task's other labels. The command reads the labels before and after the write and exits 5 unless the stored set equals the earlier set with exactly that change applied. When the label is already in the requested state, the command writes nothing and only confirms. An unknown label name exits 2 before any write.

#### Assignees

`--assign MEMBER` and `--unassign MEMBER` add or remove one assignee. `MEMBER` is a member's display name, an email address, or `me` for the authenticated member. The command resolves it fresh against the members of the task's own project through the shared name resolver, matching display names and email addresses without regard to case. An assignee change cannot be combined with a body or a section.

You can give `--assign` and `--unassign` together for two different members. When they name the same member the command exits 2 before any write. An unknown name, an email address that no member has, a name shared by several members, or `me` when the authenticated member does not belong to the project also exits 2 before any write. Messages list display names only and never print an email address.

The change goes through the hosted `manage_assignee` action with only the one member id, so the task's other assignees are never replaced. The command reads the assignees before and after the write and exits 5 unless the stored set equals the earlier set with exactly that change. When the member is already in the requested state it writes nothing and only confirms.

#### Parents

`--parent` sets or changes a task's parent, given as an identifier such as `PTC-3` or a UUID. `--clear-parent` removes it. Clearing is always an explicit flag and never a null value. The two flags cannot be given together, and neither can be combined with a body or a section. The command refuses that before it opens a connection.

The parent must be in the same project as the task. Before any write the command refuses a parent in another project, the task itself, and a parent whose ancestor chain already contains the task, because that would create a cycle. It then updates the task. The update response is the confirmation when it holds the stored parent. Otherwise the command reads the stored parent once and exits 5 if it does not match. Setting a parent that is already stored, or clearing a task that has none, writes nothing.

`task create` takes the same `--parent` option and applies the same checks before it creates the task. It confirms the parent from the write response or one readback. If that fails, it reports the created task so you can repair it.

#### Combined changes

One `task update` call can combine `--name`, `--state`, `--priority`, `--add-label`, `--remove-label`, `--assign`, `--unassign` and `--parent` or `--clear-parent`. An agent that moves a task, labels it and assigns it needs one call, not three.

The command resolves every name first: the state, each label, each member and the parent, including the parent's project and cycle checks. An unknown or ambiguous name exits 2 before anything is written. It then reads the task once and applies the changes in a fixed order. The first write is one hosted `update` that carries the name, state, priority and parent together. The second is one `manage_label` call that adds and removes the labels. The last are `manage_assignee` calls, first to assign and then to unassign. A change that is already in place is not written. Finally the command reads the task back once and compares every requested change with the stored value. It prints the task `id` and each changed field as stored, with assignees shown by id and display name only. A call that makes only one kind of change, such as a single label or a single assignee, prints the same result as it did before changes could be combined.

When a write fails part of the way through, the command exits 5 with a message that names the changes it applied, the change that failed and the changes it did not attempt. The message says whether Plane refused the failed change, in which case that change altered nothing, or whether its outcome is unknown. The same message appears when every write was sent but the final readback failed or did not match. The command repeats a write only after a read proves it was not applied, as described in the next section. It never retries a write whose outcome is unknown, so check the task with `task show` before you run the update again.

### Uncertain outcomes of state, label, assignee and parent changes

When a state, label, assignee or parent write ends with an uncertain outcome, such as a rate limit (HTTP 429), a server error or a transport failure, the command settles the outcome itself. It reads the changed field again through the same connection, so the read waits for the shared rate budget and for any rate limit Plane reported.

- If the new value is stored, the command reports success and sends nothing again.
- If the old value is still stored, the read proves the change was not applied, and the command sends the write once more. When that second write fails too, its error is returned.
- If the read fails, or the stored value matches neither the old nor the new value, the original uncertain error is returned and you must check the task yourself.

A rate limit that asks for a wait of more than 60 seconds is returned at once. A definite refusal, which proves nothing changed, is never retried. Creates, comments, body and section edits, names and priorities are not settled this way, because their outcome cannot be compared safely. For those, check the remote state before you repeat a write. To make the check possible, `task update --state` on its own reads the task's state once before it writes. [Decision 0009](decisions/0009-settle-uncertain-writes-by-reading-back.md) records the rule.

### Errors from Plane

A hosted `HTTP 403: Forbidden` on any verb exits 4 with `Plane refused access (HTTP 403): check PLANE_PROJECT and that the API key can see that project`. Check `PLANE_PROJECT` and the key's project membership.

Other remote errors keep fixed messages, and the CLI never echoes remote text.

- A general failure prints `Plane MCP request failed; remote outcome must be checked`, or `Plane MCP tool failed; remote outcome must be checked` when a hosted tool call failed.
- A tool error that begins with an `HTTP 5xx` status prints `Plane MCP tool failed (HTTP <status>); remote outcome must be checked`. The status stays in the message so the GitHub evidence driver can recognise a server error and retry its reads.
- A definite client refusal is a tool error that begins with an `HTTP 4xx` status other than 403, 408, 425 and 429, optionally after Plane's `Error calling tool '<name>':` prefix. It exits 4 with `Plane refused the request (HTTP <status>); nothing was changed on the remote`, because Plane rejected the request before it changed anything.
- A tool error whose text says a feature `is not enabled for this project` prints `Plane refused the request (HTTP <status>): this feature is not enabled for the project; nothing was changed on the remote`.

A hosted delete action that succeeds returns an empty body, and the toolchain treats that as success. An empty body from any other action is an unexpected result. After an empty successful delete, and when the tool offers a `retrieve` action, the connection makes one confirming `retrieve` call on the same tool with the same arguments, paced like every other call. If Plane answers that read with HTTP 404, the delete is confirmed and the result is `{"deleted": true}`. If the read returns the object, the call fails with a fixed message saying the delete was not confirmed and the remote state must be checked. If the tool has no `retrieve` action, the result is `{"deleted": true, "confirmed": false}`.

When Plane rate-limits a request, the verb exits 4 with `Plane rate limit exceeded (HTTP 429): wait <seconds> seconds before retrying; a read can be repeated, but check the remote state before repeating a write`. This happens whether the limit arrives as a hosted tool error that begins with `HTTP 429` or as an HTTP 429 response from the MCP endpoint itself, which the MCP client library would otherwise report only as a generic error. The number of seconds comes from the endpoint's `Retry-After` header, or from a `Retry-After` value or Plane's `Expected available in <seconds> seconds` wording in the tool error, and it is capped at one hour. When Plane gives no number, or gives a date, the message says `wait before retrying` without a number. A read can be repeated after the wait. A write needs a check of the remote state first, because a verb such as `finish` or `block` makes several hosted calls and the earlier ones may already have landed. The GitHub evidence driver uses the same number of seconds when it retries a rate-limited read, up to its 30-second cap.

### The rate budget

The toolchain waits before Plane refuses a request, using a local budget of 45 requests a minute by default. Set `PLANE_RATE_BUDGET` to a whole number from 1 to 60 to change it. The facade and the CLI processes on one machine share the count, and the CLI never prints a rate note. [The rate budget](facade.md#the-rate-budget) explains how the window works and what the facade reports.

### Output of reads

Every verb returns Markdown. An element that Markdown cannot represent stays as HTML, and a notice at the end of the text names it. Give a body as Markdown with `--md` or `--md-file`. Some CLI commands also accept ready-made HTML through `--html` or `--file`, which the facade does not offer. `page show` returns `name` and the Page's Markdown `body`, the same name that `page create` takes, and accepts `--section`. `comment list` returns each comment as a row of `id`, Markdown `comment` (converted from `comment_html`), `created_at` and `author` (the commenter's display name), with `--all` available for a complete list.

Task descriptions, Page bodies and comments share one converter. It preserves unknown HTML elements and adds an explicit notice, with one exception. A body whose whole content is a single outer `<div>` without attributes is treated as having no wrapper, and the converter converts its children normally, so no HTML and no notice appear. A `<div>` with attributes, a `<div>` beside other top-level content, two or more top-level `<div>` elements, and a `<div>` nested inside the converted content are still preserved as HTML with the notice.

Empty list items are left out of the Markdown. A notice gives their number and says that `task repair` removes them. The supported conversion subset is headings, nested and ordered lists, code spans and blocks, bold and italic text, links and tables. A shared `ReadSession(call)` keeps project state, label and member names cached for later verbs in the same hosted session.

### Markdown writes

`task create` takes a name, an explicit priority and a UTF-8 Markdown body. `--md TEXT` supplies the body directly, and `--md-file PATH` reads a file (`-` reads standard input).

```sh
mise run plane:cli -- task create --name "Add profile export" --priority high --md-file task.md
mise run plane:cli -- task create --name "Add profile export" --priority high --md-file task.md --module 00000000-0000-0000-0000-000000000001 --blocked-by PTC-12
mise run plane:cli -- task create --name "Add profile export" --priority high --md-file task.md --state Todo --label bug --assignee me
mise run plane:cli -- task create --name "Add profile export" --priority high --md-file task.md --label bug --start
mise run plane:cli -- task update PTC-12 --section Acceptance --md-file acceptance.md
mise run plane:cli -- comment add PTC-12 --md "**Verified** the acceptance checks."
```
`task create` can also set the new task's initial state, labels and assignees, and can start it, so no second call is needed once the new identifier is known.

- `--state` takes a state name or UUID of the project.
- `--label` takes one or more label names.
- `--assignee` takes one or more members, each given as a display name, an email address or `me`.
- `--start` applies the same rules as `task start`: the task moves to the project's In Progress state and its start date is set to today unless it already has an earlier one. It cannot be combined with `--state`, because it chooses the state itself.

The label `awaiting-decision` is refused at creation, because it belongs to `task block` and `task unblock`. Every name is resolved before the task is created, so an unknown, ambiguous or non-member name is refused and nothing is created. After the task exists, the steps run once each in this order: parent, module, dependencies, state, labels, assignees and start. The command then reads the task back and prints its stored `state`, `labels`, `assignees` and `start_date` next to the new `id`. If a step fails after the task was created, the command exits 5 and the message names the new task's id, the step whose outcome is unknown and the steps that were not attempted. Nothing is retried, so inspect the task before you repeat any step.

A new task requires level-two `Context`, `Scope` and `Acceptance` headings, in that order. Optional sections follow the shared layout definition: `Files` after Context, `Preconditions` after Scope, then `Dependencies` and `Notes` after Acceptance. Scope and Acceptance require lists. Unknown, duplicate or out-of-order section headings are refused. Priority must be urgent, high, medium or low. A description with more than 1,500 UTF-8 bytes of stripped text emits a warning.

The Markdown subset supports headings, nested and ordered lists, code spans and blocks, bold and italic text, links and tables. A bare address that starts with a scheme, such as `https://example.com` or `mailto:a@example.com`, becomes a link. Inside a code span or code block it stays plain text. Text without a scheme, such as `README.md`, `www.example.com` or `git@github.com`, is not turned into a link, so write those as `[text](https://...)` when you want a link. Raw HTML is escaped. Other Markdown constructs are refused, and the message names the unsupported tag.

Creation validates the body before opening a connection, returns `id` and `sequence_id`, and confirms its stored fields from the create response. Module assignment is verified by listing module work items. Dependencies become blocked-by relations through the existing relation planner. A failed verification or follow-up reports the created task ID for recovery and makes no automatic retry.

`task update --section` replaces only a layout section's body. It requires one Markdown input option and accepts no simultaneous name, state or priority change. It refuses level-one and level-two headings in the replacement. Existing unknown or duplicate section headings prevent the write. The response must preserve the parsed elements and text outside the changed section, including unknown HTML. Editor metadata and list paragraph wrappers are normalised for comparison. A missing or mismatching response fails verification. A section update also removes empty list items and empty paragraphs from the rest of the description, so it repairs a damaged task as a side effect.

Every HTML body the CLI sends, whether converted from Markdown or given with `--html` or `--file`, has the whitespace between block elements removed. Plane's web editor turns each such whitespace text node into an empty paragraph, or an empty bullet inside a list, and saves that change back as soon as someone opens the task. Whitespace inside code blocks and between inline elements is kept.

`comment add` accepts the same Markdown options and confirms its ID and comparable body from the create response. It prints only the new comment's `id` and `created_at`. Its HTML options keep their meaning. `task update --html` and `--file` continue to replace the full HTML description and verify it through a reread.

### Repair damaged descriptions

```sh
mise run plane:cli -- task repair PTC-12
mise run plane:cli -- task repair --all
mise run plane:cli -- task repair --every-project --apply
```
`task repair` cleans one task description that was damaged by the editor behaviour described above. It removes empty list items and empty paragraphs, and it removes whitespace between block elements. A description with only that whitespace shows no empty bullets yet, but the editor adds them as soon as someone opens the task, so `repair` treats it as damaged too. The command writes nothing when the description needs no change. Otherwise it applies the same changed-since-read guard and response check as `task update --section`, and it also checks that the stored description has no whitespace left between blocks. The result reports whether the task was repaired, how many empty list items were removed, and whether whitespace was removed.

`task repair --all` checks every task in the project, and `task repair --every-project` checks every task in every project in the workspace. Both are dry runs by default: they read every task, write nothing and list the identifiers of the tasks that need repair. Add `--apply` to repair those tasks.

Each task is read again before it is written, so a task that was repaired or edited in the meantime is handled correctly. When Plane reports its rate limit, the command waits for the time Plane names, or a growing interval when Plane names none, and then tries again. A task that still fails, for example because someone changed it while the command was running, is listed under `failed` with the reason, and the command continues with the next task. The result gives the number of projects and tasks checked, the affected task identifiers, the number repaired and the failures. Bulk repair checks many tasks, so it can take several minutes on a large workspace, and it shares the API key's rate limit with every other client that uses the key.

### Lifecycle commands

```sh
mise run plane:cli -- task start PTC-12
mise run plane:cli -- task pause PTC-12 --done "Changes tested" --remaining "Review" --next "Open PR"
mise run plane:cli -- task block PTC-12 --question "Which option?" --option "A" --option "B"
mise run plane:cli -- task unblock PTC-12
mise run plane:cli -- task finish PTC-12 --done --comment "Merged in PR 42; check passed."
mise run plane:cli -- task finish PTC-12 --done --release PTC-20 --comment "Merged in PR 42; check passed."
```
Lifecycle commands apply the project's state and date rules and print one plain-text line. Through the facade, the same verbs return a small JSON object that holds the fields each verb has already confirmed, so no read is needed after a lifecycle call. [Facade tools](facade.md) describes that object.

- `start` sets In Progress and today's start date, and keeps a start date that is today or earlier.
- `pause` records Done, Remaining and Next in a comment and moves the task to Backlog.
- `block` records the question and options, adds `awaiting-decision` and moves the task to Backlog. `--keep-active` keeps the task's state.
- `unblock` removes that label and keeps the state.
- `finish` sets `target_date` to today and reports the previous date. Without `--done` it changes only the date and leaves the task in its current state. With `--done` it also moves the task to Done. Pass `--done` once the acceptance criteria are met and the change is merged.
- `finish --release REF` needs `--done`. It adds a `blocked_by` relation from the release task to the finished one. It checks that the release task is open and in the same project, and it never changes the release task's state or dates. The relation is written before the state, so a rerun after a failed state write completes the finish.

Shipping the change is separate work that belongs to the task for the next release or deployment.

`start`, `unblock` and `finish` also accept an optional `--comment` holding Markdown, such as the evidence for a finished task. The comment is posted once, only after the state change has been confirmed, and the printed line ends with the new comment's id. If the change succeeds but the comment cannot be stored, the line says the comment was not posted and that you must not repeat the change. Repeating the command with the same `--comment` then posts only the missing comment. A blank comment is refused before any write. When `finish` is given `--done`, `--release` and `--comment` together, it links the release task first, then changes the state and posts the comment last, so a failure in an earlier step never leaves a comment that describes a change that did not happen.

States resolve by case-insensitive name first, then by the sole state in the matching group. The command reports ambiguous candidates. The project must already have the `awaiting-decision` label. A transition that is already complete prints `unchanged` and makes no write. A snapshot identifies each pause or block occurrence, and retries reuse its comment after a partial label or state failure. The same text in a later lifecycle cycle receives a new comment. Comments escape user text, and label operations preserve other labels.

Every lifecycle command accepts `--if-unchanged-since TIMESTAMP`. Read a snapshot with `task show REF --fields updated_at` and pass that exact timestamp to refuse a changed task before any write, with exit code 6. The check is best effort, because Plane has no conditional write and its editor may update the timestamp while it normalises HTML. Without the option the command reads the current item and applies the transition.

The toolchain verifies every field a lifecycle create or update writes, whether state, start date or target date. A hosted response can omit a written field or hold null for it, so a returned object is not proof by itself. When the response lacks any written field or holds null for it, the toolchain makes exactly one readback limited to the written fields and compares each value. It accepts a state as an id or a nested object and dates as date strings. A value that differs from what was written is refused as a failed readback. A response without an object also receives one readback. Label management receives a readback because it returns no object.

### Paged lists

Every paged list command (`task list`, `task label_tasks`, `task history`, `module tasks`, `comment list` and `intake list`) prints a JSON document with `results`, `total_count` and, only when another page exists, `next_cursor`. Pass that value as `--cursor` to read the next page. With `--all` the result is the plain list of every row.

### Comments

```sh
mise run plane:cli -- comment list PTC-12
mise run plane:cli -- comment add PTC-12 --html "<p>Deployed.</p>"
mise run plane:cli -- comment show PTC-12 00000000-0000-0000-0000-000000000000
mise run plane:cli -- comment update PTC-12 00000000-0000-0000-0000-000000000000 --md "**Deployed** and verified."
mise run plane:cli -- comment delete PTC-12 00000000-0000-0000-0000-000000000000 --destructive
```
`comment list` takes `--per-page`, `--cursor` and `--all`.

`comment show` takes the task reference and the comment UUID and prints that comment's `id`, Markdown `comment`, `created_at` and `author`, never HTML. Plane answers HTTP 404 both for a comment that does not exist and for one that belongs to another task. The command reports that answer as "Comment not found on this task" and does not claim the comment exists nowhere.

`comment update` takes the same two arguments and a body given only as Markdown with `--md` or `--md-file`. It refuses HTML before any request, compares the stored body with the one it sent, prints the comment `id` and `updated_at`, and exits 5 when the stored body differs.

`comment delete` removes one comment of the named task. It takes the task reference and the comment UUID, which `comment list` shows as `id`. It deletes only when the owner has asked for that exact removal, and it exits 2 before any request to Plane unless you pass `--destructive`. The command first reads all the task's comments and deletes the comment only when that read shows it. A comment that is already absent is treated as unchanged, so repeating the command is safe. A comment that is not in the task's comments, including one that belongs to another task, is reported as `already absent` from this task, and nothing is deleted. After the delete the command reads the task's comments again and prints the task, the comment `id`, whether the comment was `deleted` or `already absent` from this task, and a statement that the follow-up read no longer shows it on this task. `already absent` says only that the task does not list the comment, not that the comment no longer exists anywhere. If the follow-up read still shows the comment, the command exits 5.

### Pages

```sh
mise run plane:cli -- page list
mise run plane:cli -- page show 00000000-0000-0000-0000-000000000001
mise run plane:cli -- page create --name "Plan" --file plan.html
mise run plane:cli -- page create --name "Design" --md-file design.md --parent PAGE_ID
mise run plane:cli -- page patch PAGE_ID --section "Risks" --md-file risks.md
mise run plane:cli -- page patch PAGE_ID --append-section "Rollback" --md-file -
mise run plane:cli -- page create --name "Notes" --html "<p>Hi</p>" --public
mise run plane:cli -- page create --name "Plan" --md-file plan.md --task PTC-12
mise run plane:cli -- page link 00000000-0000-0000-0000-000000000001 --task PTC-12
mise run plane:cli -- page attached PTC-12
mise run plane:cli -- page unlink 00000000-0000-0000-0000-000000000001 --task PTC-12 --destructive
mise run plane:cli -- page archive 00000000-0000-0000-0000-000000000001 --destructive
mise run plane:cli -- page delete 00000000-0000-0000-0000-000000000001 --destructive
```
Pages are private by default, and `--public` makes a Page visible to the whole project. `page create` accepts Markdown through `--md` or `--md-file` and keeps its HTML options (`--html` and `--file`). `--parent PAGE_ID` creates a child Page. The stored create response confirms the ID, name, access, requested parent and the complete body, using the same structural comparison as `page patch`. The output holds compact identity metadata.

`page create --task REF` also attaches the new Page to a work item, given as a UUID or an identifier such as `PTC-12`, so a Page for a task needs one call instead of `page create` followed by `page link`. The command resolves the task before it creates the Page, so an unknown task, or one in a different project from the Page, is refused and nothing is created. It then attaches the Page with the same `attach_to_workitem` action and the same reread of the attached Pages that `page link` uses, and the output adds `attached: true` and `task_id`. If the Page is created but the attachment fails or is not confirmed, the command still exits 0 with the Page identity, `attached: false`, an `attachment_error` and a note saying that the Page exists but was not attached. Run `page link` with the returned Page ID to retry, and do not create the Page again.

`page patch` takes exactly one of `--section HEADING` and `--append-section HEADING`, together with `--md` or `--md-file` (`-` reads standard input). It converts the supplied Markdown before it connects. A replacement keeps the matching heading and replaces its content through the next heading of the same or higher level. A missing or duplicate heading prevents the update. Appending adds a level-two heading and refuses an existing title. Heading matching ignores case and surrounding whitespace.

A patch makes one retrieve, a second retrieve just before the write, and one update. The hosted update accepts no version precondition, so the second retrieve is the guard. When the body or the `updated_at` value differs from the first read, the patch writes nothing and exits 6 with a message that the Page changed, so you can read it again and repeat the edit. A small window remains between the second retrieve and the update, because Plane has no conditional write. `task update --section` applies the same guard to the task description. Locked and archived Pages are refused before writing.

The update response must preserve the expected parsed elements and text across the whole Page, including the unchanged sections and embedded resource identities. Editor metadata, list paragraph wrappers and equivalent bold tags are normalised for comparison. Success prints one line with the Page ID and old and new HTML body sizes in UTF-8 bytes.

A failed update exits non-zero and prints the pending Markdown for recovery. The known document refusal keeps its safe `HTTP 403: Forbidden: Failed to update page document` reason. Other remote error details use the transport's fixed message to protect credentials and response bodies. Failed and uncertain writes are attempted once, so inspect the Page before you resubmit the pending content. The pending Markdown travels in its own error type, so no tool error message ever contains text you supplied. The facade returns the same text to its caller when a `page patch` fails.

`page link PAGE_ID --task REF` attaches a Page to a work item with the official `page` `attach_to_workitem` action. The Page must exist, and a missing Page fails before any write. The command reads the work item's attached Pages first (`list_workitem_pages`) and attaches nothing when the Page is already there, so rerunning is safe. It then rereads them and exits 5 if the Page is missing. It prints `created`, `page_id` and `title`. It never edits the Page and never detaches one.

`page attached TASK` is read-only. It lists the Pages attached to a work item, given as a UUID or an identifier such as `PTC-12`, with the official `page` `list_workitem_pages` action, the same read that `page link` performs. It prints a list of lean rows that each carry the Page `id` and `name`. A task with no attached Pages prints an empty list. Use the `id` with `page show` to read a Page.

`page archive`, `page delete` and `page unlink` take a Page out of view, out of storage or off one task. Each changes exactly one thing and runs only when the owner has asked for that exact removal, and each exits 2 before any request to Plane unless you pass `--destructive`. Each also reads the result again and prints the Page `page_id` and `title`, a `status` and a `verified` sentence stating what the follow-up read showed. If the follow-up read contradicts the change, the command exits 5.

`page archive PAGE_ID` reads the Page first. It archives the Page with the official `page` `archive` action unless the read already shows `archived_at`, in which case it reports `already archived` and sends nothing. After archiving it reads the Page again and requires `archived_at` to be set. A Page that cannot be read in this project, including one that belongs to another project, fails with exit code 2 and nothing is archived. A live check on Plane Cloud on 12 December 2026 confirmed that an archived Page stays retrievable in its project with `archived_at` set, unlike an archived module or task, so the follow-up read finds it. The same check showed that the hosted `page` `retrieve` and `archive` actions answer HTTP 404 when `project_id` is missing, which is why both commands always send the project.

`page delete PAGE_ID` deletes a Page with the official `page` `delete` action. The hosted service deletes only a Page that is archived first, so the command exits 2, before any delete request, when the Page read does not show `archived_at`. Run `page archive` first and then `page delete`. They are separate commands because each makes one change. A Page that cannot be found in this project is reported as `already absent` and nothing is sent. After the delete the command reads the Page again, and the delete counts only when that read no longer finds the Page. HTTP 403 and 404 both count as not found for that read. In the live check on 12 December 2026, Plane Cloud deleted an archived Page and the follow-up read answered 404. If Plane refuses the delete and the Page is still stored, the command fails with a message saying that nothing changed, and it never reports success. Plane Cloud has refused Page deletion for at least one workspace ("the service refuses Page deletion"), so a delete may fail until the owner removes the Page in the Plane interface.

`page unlink PAGE_ID --task REF` detaches a Page from a task, given as a UUID or an identifier such as `PTC-12`. It reads the task's attached Pages with `list_workitem_pages`, finds the link for that Page and sends `detach_from_workitem` with the link id, which is the `id` of the attached-Page row and differs from the Page id. A Page that the task does not list is reported as `already unlinked` and nothing is sent. After the detach it reads the task's attached Pages again, as `page attached` does, and requires the Page to be absent. The command does not archive or delete the Page itself.

### Relations

```sh
mise run plane:cli -- relation list PTC-12
mise run plane:cli -- relation add PTC-12 PTC-3 PTC-4
mise run plane:cli -- relation add PTC-12 PTC-3 --type blocking
mise run plane:cli -- relation delete PTC-12 PTC-3 --destructive
```
`--type` is one of `blocking`, `blocked_by` (the default), `start_before`, `start_after`, `finish_before` or `finish_after`. The direction is from the first task's point of view. The tasks must be distinct, and a task cannot relate to itself. `relation list` prints the related tasks grouped by relation type, each with its `id`, `identifier` and `name`, and leaves out relation types that have no tasks. `relation add` prints the same grouped listing when it confirms a relation of a type other than `blocked_by`.

`relation delete` removes the named relations of one `--type` (default `blocked_by`) and takes the same task references as `relation add`. It deletes only when the owner has asked for that exact removal, and it exits 2 before any request to Plane unless you pass `--destructive`. The command first reads the task's relations and deletes each named relation that is present. A relation that is already absent is treated as unchanged, so repeating the command is safe. It then reads the relations again and prints, for each relation, the task, the related task, the type and whether it was `deleted` or `already absent`, together with a statement that the follow-up read no longer shows it. If the follow-up read still shows a relation, the command exits 5.

### Lookups

These read verbs return lean rows and write nothing.

```sh
mise run plane:cli -- task search "read verbs"
mise run plane:cli -- task projects
mise run plane:cli -- task states
mise run plane:cli -- task labels
mise run plane:cli -- task state_show "In Progress"
mise run plane:cli -- task label_show awaiting-decision
mise run plane:cli -- task label_tasks awaiting-decision --all
mise run plane:cli -- task members
mise run plane:cli -- module tasks MODULE_ID --all
```
`task search` sends only the text to the hosted `workitem` `search` action. The hosted search takes no project, page size or cursor, and Plane Cloud refuses each of them with an error that lists the arguments the action does take. It also ignores `fields`. The command therefore searches the whole workspace and gets one fixed set of matches, at most ten in probes. Every match names its own project, and the command keeps only the matches that belong to the configured project (or to `--project`). A match that does not name its project is dropped too, so a result from another project is never shown. The command prints `results`, each with `id`, `identifier` and `name`, and adds `other_projects_omitted` with a count when it dropped matches from other projects. The hosted search cannot page, so the server can cut a result list short. Narrow the text when a wanted task is missing.

- `task projects` prints the workspace's projects as `id`, `identifier` and `name`.
- `task states` prints the project's states as `id`, `name` and `group`.
- `task labels` prints its labels as `id` and `name`.
- `task members` prints each project member's `id`, `name` and `role` (such as `admin`) and never prints an email address.
- `task projects`, `task states`, `task labels` and `task members` follow every page of results.
- `task state_show STATE` and `task label_show LABEL` print one state or label, found by name or UUID, as its `id` plus the `name`, `color`, `group`, `description` or `parent` that hold a value. They are reads, so the owner's switch does not apply, and an unknown name exits 2 with a message that lists the project's states or labels. [The facade documentation](facade.md#project-states-and-labels) describes them.
- `task label_tasks LABEL` lists the tasks that carry one label. It finds the label by exact name or UUID the way `task label_show` does, then lists the project's tasks with a hosted PQL filter on that label's UUID. The output has the same shape as `task list`, and the command takes the same `--fields`, `--per-page`, `--cursor` and `--all` options. It is a read, so the owner's switch does not apply, and an unknown label exits 2 with a message that lists the project's labels. For any other filter, use `task list --pql`.
- `task types` prints the project's work item types as `id`, `name`, `is_active` and, when one is set, `description`, following every page. A project with none prints `[]`.
- `task history REF` lists one task's change history, where `REF` is a UUID or an identifier such as `ABC-12`. It takes `--per-page`, `--cursor` and `--all`, and prints the same paged shape as `task list`. Each row has `id`, `created_at`, `verb` and `comment`, plus `field`, `old_value` and `new_value` when the change touched a field, and `actor`, which is the member's name or, when the project's members do not include them, their UUID.
- `task pql` prints the hosted PQL syntax reference as `detail` and `reference`. `--detail brief`, the default, is the quick reference, and `--detail full` is the whole reference. These three commands are reads, so the owner's switch does not apply.
- `module tasks` takes a module UUID and prints the module's tasks the way `task list` does, with `--fields`, `--per-page`, `--cursor` and `--all`.

### Modules

```sh
mise run plane:cli -- module list
mise run plane:cli -- module list --archived
mise run plane:cli -- module show MODULE_ID
mise run plane:cli -- module create --name "Local facade" --status planned --start-date 2026-12-01
mise run plane:cli -- module update MODULE_ID --status in-progress --lead MEMBER_ID --member MEMBER_ID
mise run plane:cli -- module add MODULE_ID PTC-12 PTC-13
mise run plane:cli -- module remove MODULE_ID PTC-13
mise run plane:cli -- module archive MODULE_ID --destructive
mise run plane:cli -- module unarchive MODULE_ID
mise run plane:cli -- module delete MODULE_ID --destructive
```
`module list` and `module show` print each module's `id`, `name`, `description`, `status`, `start_date`, `target_date` and `lead`. Fields that have no value are left out, so a module without a lead or dates has no such keys. `module create` needs `--name`, and `module update` needs at least one option. Both accept `--description` (plain text), `--status` (`backlog`, `planned`, `in-progress`, `paused`, `completed` or `cancelled`), `--start-date` and `--target-date` as `YYYY-MM-DD`, `--lead` with a member UUID, and `--member` once for each member UUID. An update changes only the options it is given. Invalid values exit 2 before any connection is opened.

`module list --archived` lists the archived modules instead of the open ones, and each row also shows `archived_at`. `module show` reads an archived module too: Plane answers a retrieve of an archived module with HTTP 404, so the command then looks the module up in the archived list and prints it with `archived_at`. A module that is in neither list exits 2 with a message that it was found in neither the open nor the archived modules.

`module add` and `module remove` take a module UUID and one or more task references, which must be distinct and in the module's project. They check that the module exists, read its work items, send one write for the tasks whose membership must change, and read the work items again. They print `module_id`, the number of tasks `changed` and the task UUIDs. Rerunning is safe, because tasks that already have the wanted membership are not written again.

`module archive` and `module delete` take a module UUID and act only when the owner has asked for that exact change. Each exits 2, before any connection or request to Plane, unless you pass `--destructive`. Plane's behaviour, verified live on 12 December 2026, shapes both commands.

- Plane archives only a module whose `status` is `completed` or `cancelled` and answers any other module with HTTP 400, changing nothing.
- After a successful archive, Plane's `module retrieve` answers HTTP 404 although the module still exists. `module list` with `archived` set to true returns it with `archived_at` set, and the normal list does not.
- Plane's `delete` of an archived module has not been tried, because the toolchain cannot read an archived module first. After `module unarchive`, `delete` succeeded.

`module archive` reads the module. If the read finds it with a `status` other than `completed` or `cancelled`, the command exits 2 with a message that says nothing changed, and it sends nothing. Otherwise it sends the hosted `archive` action once and then checks the archived list, not a retrieve, for the module with `archived_at` set. A hosted HTTP 400 is reported as exit 2 with the statement that nothing changed, never as success. The command prints the module id, its `name`, a `status` of `archived` or `already archived`, and a `verified` sentence that states the `archived_at` value. When the read answers 403 or 404, the command looks in the archived list. A module found there is `already archived` and nothing is sent. A module in neither list, including one in another project, exits 2 with `Module not found in project; nothing was changed`. If the archived list does not show `archived_at` afterwards, the command exits 5.

`module delete` reads the module. When the read answers 403 or 404 it checks the archived list. A module that is archived is refused with exit 2 and a message that it must be unarchived first, and nothing is sent, because the connection's own read before a delete would get 404 and refuse anyway. A module in neither list, including one in another project, is reported as `already absent` and nothing is sent. Otherwise the command sends the hosted `delete` action once, reads the module again and also checks the archived list. It prints the module id, its `name`, a `status` of `deleted` or `already absent`, and a `verified` sentence. If the module is still found in either list, the command exits 5, and the connection's own confirming read fails the call earlier with exit code 4. Deleting a module does not delete its work items. Plane keeps them in the project and removes only their link to the module, as the Plane documentation states. This was not exercised against the live service.

### Archive and delete tasks

`task archive` and `task delete` take a task UUID or an identifier such as `PTC-12` and act only when the owner has asked for that exact change. Each exits 2, before any connection or request to Plane, unless you pass `--destructive`. Archiving is the less destructive choice and the default way to put a finished task out of sight, because an archived task keeps its history and can be unarchived while a deleted task cannot be recovered.

Plane's behaviour, verified live on 12 December 2026 with a scratch task, shapes both commands.

- Plane archives only a task whose state is in the `completed` or `cancelled` group and answers any other task with HTTP 400, changing nothing.
- After a successful archive, Plane's `workitem retrieve` answers HTTP 404 although the task still exists. The archived list (`list_archived`) returns it with `archived_at` set.
- Plane's `retrieve_by_identifier` also answers 404 for an archived task. `task archive` and `task delete` therefore accept 403 or 404 there and then look the identifier up in the archived list of the project that its prefix names.
- A delete of an archived task is never sent, because the connection reads the task before every delete and that read answers 404. Whether Plane itself would delete an archived task is unknown.
- Plane unarchives a task through the same `archive` action with `archive` set to false. This was verified live, and the action needs no `destructive` flag, so `task unarchive` does not either.

`task archive` reads the task and the state's group. A task whose state group is not `completed` or `cancelled` exits 2 with a message that says nothing changed, and nothing is sent. Otherwise the command sends the hosted `archive` action once and then checks the archived list, not a retrieve, for the task with `archived_at` set. A hosted HTTP 400 is reported as exit 2 with the statement that nothing changed, never as success. It prints the task identifier, its `id` and `name`, a `status` of `archived` or `already archived`, and a `verified` sentence that states the `archived_at` value. When the read answers 403 or 404, the command looks in the archived list. A task found there, by UUID or by identifier, is `already archived` and nothing is sent. A task in neither list exits 2 with `Task not found in project; nothing was changed`, and an identifier from another project than `--project` exits 2 because the task is not in the project given. If the archived list does not show `archived_at` afterwards, the command exits 5.

`task delete` reads the task. When the read answers 403 or 404 it checks the archived list. A task that is archived is refused with exit 2 and a message that it must be unarchived first, and nothing is sent. A task in neither list is reported as `already absent` and nothing is sent. Otherwise the command sends the hosted `delete` action once, reads the task again and also checks the archived list. It prints the task identifier, its `id` and `name`, a `status` of `deleted` or `already absent`, and a `verified` sentence that says whether the follow-up read answered HTTP 404 or HTTP 403, which the connection already treats as confirmation of a delete. If the task is still found in either list, the command exits 5, and the connection's own confirming read fails the call earlier with exit code 4.

`task archived` lists the archived tasks. It takes `--fields`, `--per-page`, `--cursor`, `--pql` and `--all`, and it prints the same shape as `task list`. Unless you pass `--fields`, each row shows the name, state, priority and `archived_at`.

`task unarchive` takes a task UUID or an identifier such as `PTC-12`. Plane answers a retrieve of an archived task with HTTP 404, so the command looks the task up in the archived list first, using the project that the identifier prefix names. A task that is not in the archived list but can be read is reported as `already open`, and nothing is sent. A task in neither place exits 2 with a message that the task was not found. Otherwise the command sends the hosted `archive` action once with `archive` set to false, then checks that the task has left the archived list and can be read again. It prints the task identifier, its `id`, a `status` of `unarchived` or `already open`, and a `verified` sentence. If the follow-up reads contradict the change the command exits 5.

`module unarchive` takes a module UUID and changes shared configuration, so it runs only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true`. With the switch off it exits 2 before the CLI opens a connection. It looks the module up in the archived list. A module that is not archived but can be read is reported as `already open`, and a module found in neither place exits 2. Otherwise it sends the hosted `unarchive` action once and checks that the module has left the archived list and can be read again. It prints the module id, its `name`, a `status` of `unarchived` or `already open`, and a `verified` sentence. If the follow-up reads contradict the change the command exits 5.

### Project states and labels

`task state_create`, `task state_update`, `task label_create` and `task label_update` create and change the project's states and labels. They run only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in `config/local.env`, as [the owner's switch](configuration.md#the-owners-switch-for-agent-writes) describes. With the switch off, each exits 2 with a message that names it, before the CLI reads any other setting or opens a connection.

```sh
task state_create --name NAME --color '#RRGGBB' --group GROUP [--description TEXT]
task state_update STATE [--name NAME] [--color '#RRGGBB'] [--group GROUP] [--description TEXT]
task label_create --name NAME [--color '#RRGGBB'] [--description TEXT] [--parent LABEL]
task label_update LABEL [--name NAME] [--color '#RRGGBB'] [--description TEXT] [--parent LABEL]
```
`GROUP` is `backlog`, `unstarted`, `started`, `completed` or `cancelled`. `STATE` is a state name or UUID, and `LABEL` and `--parent` are an exact label name or a UUID. Each command refuses a name that would make the lifecycle verbs ambiguous, such as a second state called Done in another group or a label that differs from `awaiting-decision` only by case. It prints `warnings` when the change touches a state or label that the lifecycle verbs use, and it confirms the change by reading every changed field back. [The facade documentation](facade.md#project-states-and-labels) describes the rules in full.

`task state_delete STATE --destructive` and `task label_delete LABEL --destructive` delete one state or label. They run only while the owner's switch is on, and each also exits 2, before any request, unless you pass `--destructive` to confirm that the owner asked for that exact deletion. They refuse the states and the `awaiting-decision` label that the lifecycle verbs use, and a state that still holds work items, whose number the message gives. They read the catalogue again afterwards and print the `id`, `name`, a `status` of `deleted` or `already absent`, and a `verified` sentence. If the catalogue still lists the object, the command exits 5. The facade documentation gives the [full rules](facade.md#project-states-and-labels).

### Project settings

```sh
mise run plane:cli -- project create --name "Platform" --identifier PLT --description "Platform work"
mise run plane:cli -- project update --name "Platform team" --project YOUR_PROJECT_UUID
mise run plane:cli -- project update_features --modules --no-cycles
mise run plane:cli -- project list
mise run plane:cli -- project show
mise run plane:cli -- project features
mise run plane:cli -- project members
mise run plane:cli -- project worklog_summary
mise run plane:cli -- project archive --destructive
mise run plane:cli -- project unarchive
```
The `project` group changes the project itself. It acts on the project from `PLANE_PROJECT` or `--project`, except `create`, which makes a new project and ignores both.

- `project create` needs `--name` and `--identifier`, the short key such as `ABC`, and accepts `--description` as plain text. The identifier cannot be changed afterwards.
- `project update` takes `--name` and `--description` and needs at least one. It has no `--identifier` option.
- `project update_features` takes `--cycles`, `--modules`, `--views`, `--pages` and `--intakes`, each with a `--no-` form to turn the feature off, and needs at least one. It prints the project and each changed feature as stored.
- `project list` is a read. It prints the workspace's projects as `id`, `identifier` and `name`, the same as `task projects`.
- `project show` is a read. It prints the project's `id` with the `name`, `identifier`, `description` and `archived_at` that hold a value.
- `project features` is a read. It prints the project and each feature switch the hosted `get_features` action reports as `true` or `false`.
- `project members` is a read. It prints each member's `id`, `name` and `role` without email addresses, the same list as `task members`.
- `project worklog_summary` is a read. It prints the project's logged time totals.
- `project archive` needs `--destructive`, only when the owner asks, and exits 2 without it. It is not behind the owner's switch.
- `project unarchive` is behind the owner's switch.

`project create`, `update`, `update_features` and `unarchive` run only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true`. With the switch off each exits 2 before the CLI opens a connection. Empty `--name` or `--identifier` values are usage errors. [The facade documentation](facade.md#project) describes the other fields and the actions that stay behind `raw`.

Each write is confirmed from the stored response when that response holds every sent value. Otherwise the command reads the project once. A create response without a project id cannot be read back, so it exits 5. `archive` and `unarchive` check `archived_at` on the stored object and print the project, a `status` of `archived` or `unarchived`, and the lean project fields. If Plane answers `archive` without `archived_at` and then refuses the read with HTTP 403 or 404, the command exits 5, because the archive may have happened. A live check on Plane Cloud on 13 December 2026 showed that `retrieve` still returns an archived project with `archived_at` set, so a successful `project archive` reports success.

### Intake

```sh
mise run plane:cli -- intake list --status pending --all
mise run plane:cli -- intake show PTC-12
mise run plane:cli -- intake add --name "Export profiles" --priority low --md-file request.md
mise run plane:cli -- intake accept PTC-12
mise run plane:cli -- intake decline PTC-12
mise run plane:cli -- intake snooze PTC-12 --until 2027-01-05
mise run plane:cli -- intake duplicate PTC-12 --of PTC-3
mise run plane:cli -- intake delete PTC-12 --destructive
```
`intake list` prints lean rows with the status as a word (`pending`, `declined`, `snoozed`, `accepted` or `duplicate`), and `--status` keeps one status after following every page. `intake show` prints the item with its body as Markdown. A task reference here is an identifier or a work item UUID in the configured project.

`intake add` needs `--name`, `--priority` and Markdown in the task description layout. It checks the body before it opens a connection, confirms that Intake is enabled, refuses with the names of any matching tasks or pending Intake items, and then creates the item and reads back what was stored. `--force` skips only the duplicate check. [Intake in the facade documentation](facade.md#intake) describes the duplicate rule.

`intake accept`, `decline`, `snooze` and `duplicate` run only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in `config/local.env`, as [the owner's switch](configuration.md#the-owners-switch-for-agent-writes) describes. With the switch off, they exit 2 with a message that names it, before the CLI reads any other setting or opens a connection. With it on, each one confirms the change by reading the item back, and `duplicate` also checks the stored duplicate target.

`intake delete` removes one Intake item, which is also a triage decision, so it needs two things. The owner must have set `PLANE_AGENT_CONFIG_WRITES=true`, as for the four triage verbs, and you must pass `--destructive` to confirm that the owner asked for this exact removal. Without `--destructive` the command exits 2 with `Destructive hosted action; pass destructive true only when asked`. With the owner's switch off it exits 2 with a message that names the switch. In both cases it opens no connection.

Otherwise the command confirms that Intake is enabled, resolves the task reference to the work item, reads the item, sends the hosted `intake` `delete` action and reads the item again. It prints the item's `id`, `issue`, `sequence_id` and `name`, an `outcome` of `deleted` or `already absent`, and a `verified` sentence. Plane answers a read of a deleted item with HTTP 403 or 404, and the `verified` sentence says which one confirmed the deletion. An item that is already absent is left unchanged, no delete request is sent, and the `verified` sentence says that nothing was sent. Repeating the command with the work item UUID is therefore safe.

Whether a task identifier such as `PTC-12` still resolves after its Intake item is deleted has not been confirmed against Plane, so use the UUID to check an item that may already be gone. If the item is still found after the delete, the command fails. The connection's own confirming read fails the call with `Plane delete not confirmed: the object still exists; check the remote state` and exit 4. If that read were ever skipped, the follow-up read of this command would exit 5.

### Relation plans

`relation plan` adds many `blocked_by` relations from a JSON file. The file is a list of pairs, or an object with that list under `pairs`:

```json
[{"blocked": "ABC-12", "blocker": "ABC-7"}, {"blocked": "ABC-12", "blocker": "ABC-9"}]
```
```sh
mise run plane:cli -- relation plan plan.json
mise run plane:cli -- relation plan plan.json --apply --pause 1
```
The default is a dry run. It prints what is missing and writes nothing. `--apply` writes. Checks run first, and any failure stops the run before the first write.

- Offline checks: identifiers must be well formed, no item may block itself and the plan must have no cycle. Duplicate pairs are merged.
- Remote checks: every item must exist and be in the project (`--project` or `PLANE_PROJECT`). Existing relations are read transitively and added to the cycle check. A failed read stops the run.

`--apply` adds only the links that are missing, one write per blocked item, and then rereads that item. A link missing on reread exits 5. `--pause SECONDS` (default 0.5) waits between items. Rerunning is safe because the command writes only what is still missing, so there is no receipt file. It never deletes a relation and never removes a link to break a cycle.

The cycle check follows existing `blocked_by` and `blocking` relations transitively from the plan items, so it finds a cycle through items outside the plan. It reads at most 500 items. If the walk reaches more, the run stops with an error and writes nothing, so split the plan. A missing link is detected from the `blocked_by` list of the blocked item, the same way `relation add` confirms a write. If a write or its reread fails, the CLI prints the links already written and the failing item on standard error and then exits as usual. Rerun to finish. You write the plan by hand or with your own script, and no Markdown extractor exists.

### Body options

`--html TEXT` or `--file PATH` supplies an HTML body. Use `--file -` to read standard input. Files must be UTF-8. An empty body is a usage error.

## Measurement

The [benchmark method](benchmark-method.md) describes both benchmarks for independent verification, and the [published facade comparison](facade.md#benchmark-results) shows how to report results. Use the read-only measurement to compare compact payload sizes.

```sh
mise run plane:measure -- --project 00000000-0000-0000-0000-000000000001 --task PTC-12
```
`measure` reports how many result bytes typical reads return, wide (whole list filtered locally, whole work item) versus lean (`pql`, `fields`, `count`, `retrieve_by_identifier`). Each scenario row gives `wide_bytes`, `lean_bytes` and `saved_percent` (`null` when the wide read returned nothing). Bytes are each decoded result as compact UTF-8 JSON, summed over every page. They are not wire bytes. The command needs an explicit `--project` (`PLANE_PROJECT` alone is refused) and a `--task` identifier in that project. It refuses any write action and prints no identifiers or names.

- `--page` adds Page read and hypothetical section-update request measurements.
- `--child-page`, with `--page`, also adds a whole-Page versus child-Page comparison.
- `--baseline-only` runs the schema, skill and hypothetical request scenarios without the whole-project task reads. Add `--page` for the two Page scenarios. This mode cannot be combined with `--child-page`.
- Scenario rows also give `wide_requests`, `lean_requests`, `wide_seconds` and `lean_seconds`, the number of hosted requests and the elapsed time for each side.
- The `gate resolution` scenario compares the earlier whole-project listing with the single retrieve by identifier that the pull request gate now makes for each referenced task.

Facade comparison rows give the local facade a lean side.

- The `hosted tool schemas` row compares the hosted `tools/list` result with the facade's own `tools/list`, built offline.
- `Page read` compares the hosted Page retrieve with `page show`.
- `Page section update request` compares the hosted `update` payload with a `page patch` of the Page's largest section.
- `task create request` compares the hosted `workitem` create payload with `task create`.
- The `plane-tasks skill` row and the `facade instructions` row are baselines. They report their wide size and a `null` lean side.

These are payload sizes, so no write is sent, and an update response is counted as the size of the matching retrieve result.

With `--page`, two `session total` rows add up one fixed script: start a task, read its acceptance, patch one Page section, finish the task. The wide side is the skill, the hosted schemas and the hosted calls with their results. The lean side is the facade instructions, the facade schemas and the verb calls with their results. `session total, schemas loaded at start` counts every tool schema once. `session total, schemas loaded on demand` counts only the `workitem` and `page` schemas (wide) or the `task` and `page` schemas (lean). The task reads are real reads, and `--baseline-only` skips the session totals because they need task reads.

The baseline rows also report the hosted `tools/list` result, the installed template skill file and a fixed example task-create request. Rows without a comparison use `null` for `lean_bytes` and `saved_percent`. The Page update estimate changes one paragraph under the first heading, keeps the remaining body and measures the complete hosted tool-call payload. The task-create estimate includes a medium priority and Context, Scope and Acceptance sections. Neither estimate sends a write. Tool-call payloads include `name` and `arguments` and exclude transport envelopes.

The skill baseline reads `templates/project/skills/plane-tasks/SKILL.md` from this checkout. That is the file a client loads when the skill is invoked. The section files beside it load only when the agent reads one, so the row leaves them out. Record the Git revision with a published table so later skill edits stay distinguishable. Schema bytes describe the hosted listing and do not establish how many schema tokens a particular client loads into model context.

### Write benchmark

The [benchmark method](benchmark-method.md) lists every request a run makes, the dataset and project it needs, how each reported figure is computed and how to rebuild a published report from its `.runs.json` file. This section is the option reference.

`measure --write` compares what writes cost through the local facade with what the same writes cost when an agent sends them directly to the hosted Plane MCP server. Unlike the read-only measurement, it really writes. It creates tasks, Pages and modules in the project you name. It needs an explicit `--project` and refuses to run with `--task`, `--page`, `--child-page` or `--baseline-only`.

```sh
mise run plane:measure -- --project 00000000-0000-0000-0000-000000000001 --write --repetitions 3
```
The other options are:

| Option | Meaning and default |
| --- | --- |
| `--repetitions` | The number of runs. The default is 3. |
| `--pause` | Seconds between calls, at least 10, default 12, so the shared key stays under Plane's limit of 60 requests a minute. |
| `--context-tokens` | The conversation size re-sent for each extra turn. The default is 20000. |
| `--cache-share` | The share of that re-sent conversation billed as a prompt-cache read, from 0 to 1. The default is 0.9. |
| `--cache-price` | The price of a cache read as a fraction of the normal input price. The default is 0.1. |
| `--launcher` | The `plane.sh` that starts the facade. The default is the one in this checkout. |
| `--ledger` | The private file described under Failures and cleanup. |
| `--count-model` | The model used for token counting. The default is `claude-sonnet-5-5`, or `ANTHROPIC_COUNT_MODEL`. |
| `--from-runs` | Rebuild the report from a saved `.runs.json` file. See Failures and cleanup. |
| `--cleanup-ledger` | Delete what a ledger file still lists as pending. See Failures and cleanup. |

The command prints an estimate of its running time to standard error before it creates anything. It first checks that the project has backlog, started and completed states and the `awaiting-decision` label. Three repetitions take well over an hour, because every call is paced.

#### Paths and profiles

Each repetition runs the same scenarios through three paths: the facade over stdio (`facade`), a direct agent that behaves like an expert (`expert`) and a direct agent that behaves in a typical way (`typical`). The expert sends sparse `fields`, uses state and label UUIDs it cached during an unmeasured setup step and never re-reads after a write. The typical agent sends no `fields`, looks up the states or label before every change and re-reads the object after every write.

Each direct path is reported for three variants of the same recorded responses: `native` (what the hosted server returns), `mcp-wrap` (the responses as a client receives them through `tokenade mcp-wrap`) and `shell-wrap` (the output of a shell client run under `tokenade wrap`). The harness does not repeat hosted calls for the tokenade variants. It records each response once and replays it through tokenade, so the variants cost no extra hosted requests. If `tokenade` is not installed, the two tokenade variants are listed as unavailable.

#### Scenarios

The nine writes of the first benchmark (task create, section edit, comment and status change; Page create and edit; module create, edit and status change) are joined by these scenarios.

- `task_state_update`, a plain state update, so that status changes are compared like for like with the facade's `task start`.
- Reads: `task_show`, `task_list_pql` and `task_count`.
- The lifecycle verbs: `task_start`, `task_pause`, `task_block`, `task_unblock` and `task_finish`.
- `relation_add` and `module_add_task`.
- `page_edit_large`, a Page of about four kilobytes.
- `invalid_pql`, whose error response is the thing measured and is never counted as a failure.

A scenario that depends on an object that failed to be created is skipped and counted.

#### Workflow scenarios

Three scenarios measure whole jobs, so that combined calls show their savings. Every path runs them.

- `workflow_task_setup` creates a task and sets it up with a label, the authenticated member as assignee and a start.
- `workflow_task_finish` finishes a task with an evidence comment and checks that it finished. The harness creates a task of its own for it as unmeasured setup.
- `workflow_page_for_task` creates a Page and links it to a task.

The expert and typical direct paths use separate hosted calls, the typical one with its usual lookups and re-reads. The facade first tries the combined form: `task create` with the label, assignee and `start`, `task finish` with an evidence `comment`, and `page create` with a `task`. Those combined arguments may not exist in the running facade, so the harness decides at run time. If the facade refuses the arguments before acting, the harness drops that refused call from the figures, remembers the answer for the rest of the run and does the same work with separate calls. Those are `task create`, one `task update` that adds the label and assigns, and `task start`; or `comment add`, `task finish` and a `task show` to check the result; or `page create` followed by `page link`. A `task finish` that returns the stored fields counts as checked and needs no `task show`. Any other failure of a combined call is an uncertain write and fails the scenario as usual.

The report has a section named "Facade workflow forms" that states, for each combined call, whether the runs measured the combined call, the separate calls or a mixture, so figures from a facade with and without the combined verbs are not confused. The setup scenario is skipped when the project has no label other than `awaiting-decision` or the current member cannot be read, and the Page scenario is skipped when no task was created. Everything these scenarios create is recorded in the ledger. Tasks are deleted and verified like the others, and Pages are never deleted, only counted.

#### Newer verbs, cold and warm

Twelve further scenarios cover the verbs that shipped after the first benchmark.

- `search` (task search), `module_tasks`, `projects`, `states`, `labels`, `members` and `task_me` (the current member).
- `parent`, a task created with a parent, then its parent cleared and set again.
- `state_name`, a state set by name and then by name again.
- `label_name`, a label other than `awaiting-decision` added and removed by name, because the facade leaves that label to `task block` and `task unblock`.
- `assignee`, the authenticated member assigned and unassigned.
- `page_attached`, the Pages attached to a task.

Each one is measured through the facade verb and through the equivalent direct hosted calls, with sparse `fields` wherever the hosted action accepts them. The typical profile still sends none and reads before and after every write. Each verb is run twice and appears as two scenarios, `<verb>_cold` and `<verb>_warm`. Before every cold scenario the harness restarts the facade, so its per-session name cache of states, labels and members is empty, and the warm scenario then repeats the same work in that same session with the cache filled. Direct calls keep no cache, so their cold and warm figures only show how much a repeat varies.

The report lists these rows in the scenario table and again in a section named "Newer verbs, cold and warm name cache", which puts the cold and warm tokens, calls and latency side by side for each verb and path. A warm scenario is skipped when its cold scenario failed. The `label_name` scenarios need the project to have a label other than `awaiting-decision`, the `assignee` scenarios need the current member to be readable and the `page_attached` scenarios need the task and the large Page. They are skipped and counted when those are missing. The harness attaches the large Page to the task as unmeasured setup, so the attached read has a result to return. The new scenarios roughly double the length of a repetition, so do a first live run of them with `--repetitions 1`.

#### How to read the report

The report is Markdown. The scenario table and its neighbours use these columns and rows.

- `tokens` are the request plus the response of every call in the scenario, taken as the median over the repetitions, with the minimum and maximum beside it.
- `calls` and `turns` are medians. A turn is one round in which the agent sends a call, and independent lookups issued together share a turn.
- `extra-turn cost` is the number of turns after the first multiplied by `--context-tokens`, an estimate of the cost of re-sending the conversation with no prompt caching at all.
- `extra-turn cost cached` prices the same turns with prompt caching. `--cache-share` of the re-sent conversation is billed as a cache read at `--cache-price` times the normal input price, and the rest at the full price. One extra turn therefore costs `--context-tokens` times (1 minus the share, plus the share times the price). With the defaults that is 20000 times (0.1 plus 0.9 times 0.1), or 3800 full-price tokens, instead of 20000. Both settings are assumptions, not measurements, and the report states them above the scenario table.
- The totals table shows `total with turns` and `total with cached turns` side by side, and sums the scenario medians per path.
- `latency p50 s` is the median time of one call. For the facade it includes the facade's own spacing between hosted requests.
- `folding hid values` counts the identifiers or body text that a later step needed but that tokenade removed from the output. Each such value is charged as one more turn and call, plus the original response, because the agent would have to recover it with `tokenade expand-ref`.
- The setup row is the cost of the unmeasured preparation that every path makes, plus the unmeasured preparation inside a few scenarios.
- The fixed-costs table gives the tokens of the whole tool list, of only the tools used, of the server instructions and of the skill file.
- The failures table is separate from the token figures. It counts failed calls, retried reads, uncertain writes and transient `-32603` errors per profile.

#### Tokens

When `ANTHROPIC_API_KEY` is set, tokens come from Anthropic's token counting endpoint, with the cost of an empty message subtracted. Otherwise the report says so and uses the number of bytes divided by four, which is an estimate.

#### Failures and cleanup

A failed read is retried up to twice, after a longer pause. A failed write is never retried, because its outcome is unknown. The scenario is recorded as failed and the run goes on. The run also retries its preflight reads, and it ignores an error raised only while the sessions close after every call has finished.

Every object is named `[PTC-264 test] <run token> ...`. The ids and names are written to the private ledger file (mode 0600, by default in the system temporary directory) as they are created, so you can clean up an interrupted run. After each path the harness deletes the tasks and modules it created and confirms each deletion with a read. Plane answers a read of a deleted work item or module with a 403 "permission to view" error or a 404, and only that answer counts as verified. The report counts the verified deletions, the refused deletes and any survivors. If a run is interrupted, `measure --write --cleanup-ledger <file>` deletes whatever the ledger file still lists as pending and prints the same counts. Pages are created private and are never deleted or archived. The report gives their number, and their ids are in the ledger for the owner to remove.

Beside the ledger, every run writes a private `.runs.json` file (the same name with the suffix `.runs.json`) holding every recorded call, before the report is built. The file also holds the run facts: the toolchain version and Git commit, the run date, the tokenade version, the counter, every option that changes a figure and the command line with the placeholder `PROJECT_UUID`. The report prints all of these at its top. If the report step fails, `measure --write --from-runs <file>` rebuilds the report from that file without sending any tool call to Plane, so a long run is never lost. The command still opens its normal hosted session, so the environment must be configured. The rebuild uses the options stored in the file and needs no other option. An option given on the command line overrides the stored value, and the report names both values. `--from-runs` and `--cleanup-ledger` each replace a normal run, and `--from-runs` still needs `--project` and `--write` on the command line.

The report itself prints only fixed scenario names and numbers, never identifiers or names read from Plane. The facade and direct paths run one after another. Both paths are paced the same way. The harness waits `--pause` seconds before every call, and every hosted request, whether it comes from the facade or from a direct call, also passes through the shared local rate budget described in [the rate budget](facade.md#the-rate-budget). The facade makes several hosted requests for one verb, so its latency includes any wait for the budget, and a direct call's latency includes such a wait too.

## Output

Lifecycle commands and `page patch` print one plain-text confirmation line to standard output. Other commands print one JSON document, with sorted keys and two-space indent. Write commands print only what identifies the result, such as the comment `id`, and `relation add` prints the task, the relation type and the related task IDs. `page list` prints one row per Page with `id`, `name`, `access`, `parent_id`, `archived_at` and `updated_at`, and leaves out any field that is null. It still lists archived Pages, which you can tell by their `archived_at` value.

Errors go to standard error, prefixed `plane: `. A failed Page patch also prints its caller-supplied pending Markdown. The CLI keeps transport tracebacks, remote response bodies, headers and credentials out of error output.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 2 | Usage error |
| 3 | Configuration error, including Plane disabled |
| 4 | MCP, tool or transport failure, including a missing server tool |
| 5 | Write not confirmed by response or readback |
| 6 | Task or Page changed since the caller's snapshot or read |
| 130 | Interrupted |

The [reference](reference.md#exit-codes) lists the exit codes of the launcher, the facade and the installer.

## Write confirmation

Every write is confirmed before the command reports success. Decision [0007](decisions/0007-local-mcp-facade.md) sets the rule: a response that returns the stored object is the confirmation, and a call that returns nothing needs one read.

Commands that check the write response:

- `task create`, `task update --section`, `task repair`, `comment add`, `comment update`, `page create`, `page patch`, `module create` and the lifecycle verbs check what they sent in the object the server returns.
- A `task update` that changes only fields, or fields and the parent, does the same, and prints the task's `id` and the fields it changed, not the whole task.
- `task state_create`, `task state_update`, `task label_create`, `task label_update`, `intake accept`, `intake decline`, `intake snooze` and `intake duplicate` accept a response that names every sent field, and read once, limited to those fields, only when it does not.
- A lifecycle update whose response has no object gets one read.
- `module update` accepts a response that carries the module id and every sent value. When the hosted server returns a module with a null id or missing values, it reads the module once with `retrieve` and compares the sent values with that.
- `module create` cannot be read back without an id, so a create response without one fails with an error that says so. Look the module up with `module list` before any retry.

Commands that confirm by a read after the write:

- `intake delete`, where a second read no longer finds the item.
- `task archive`, where the archived list shows `archived_at`.
- `task delete`, where a second read and the archived list no longer find the task.
- `task update` with `--add-label`, `--remove-label`, `--assign` or `--unassign`, alone or combined in one call, because the hosted label and assignee actions return nothing, and with `--clear-parent`.
- `page link`, `relation add` and `relation plan --apply`.
- The `--module` step of `task create`, `module add` and `module remove`.
- The label change in `task block` and `task unblock`.

Body comparisons ignore tags and whitespace, because Plane rewrites HTML when it saves. Page creation checks its identity, name, access and requested parent, and compares the full returned body with the submitted body using the same structural comparison as a Page patch, so a different non-empty stored body is refused. A Page patch compares the expected elements and text across the full returned body.

The comparison accepts the changes Plane's editor makes when it stores a body. The editor adds classes, identifiers and default table attributes (a column or row span of one counts the same as no span), wraps list item and table cell text in paragraphs, merges a table head and body into one body, and stores bold or italic text around inline code as separate formatted runs. The comparison still fails when any text, element, heading level, link target, formatting or non-default column or row span is missing or different.

If a write is not confirmed, the CLI exits 5, normally with `plane: write not confirmed by readback; check the remote state`. The write may still have happened. Check the remote state before you resubmit.

## Limits

- Page editing uses the hosted whole-body update with a locally prepared section replacement or appended section.
- Relation tasks must all be in one project.
- The CLI does not retry. After a failed or uncertain write, check the remote state first. The exceptions are the reads and writes that the CLI settles by reading back, described earlier.
- Task comments and Pages accept HTML or the documented Markdown input options.
- No `plane` command is installed on the path. Run the CLI through `mise run plane:cli --` or `python -m plane_toolchain.cli`.
- `page` and `relation` need a server that advertises the `page` and `workitem_relation` tools, as Plane Cloud does. If the server lacks them, the CLI exits 4 with `Required MCP tool unavailable`.

## Recounting hosted raw usage from transcripts

`python -m plane_toolchain.raw_recount`, or `mise run plane:recount --`, is an offline tool that shows how often agents used the facade's `raw` tool. It reads Claude Code and Codex session transcripts in JSONL form from the files or folders you name, searching folders for `*.jsonl`. It counts each call to a `raw` tool as one (tool, action) pair, for example `state` and `list`, and it contacts no server.

The tool prints only the number of transcripts read, the number of lines that were not JSON, the total of calls and a table of pair counts. It never prints or stores message text, tool arguments, identifiers, object names or file paths. A tool or action that is not a short lower-case word is counted under `(other)` instead of being shown. A call with no tool or action is counted under `(none)`. A call that Claude logs again while streaming is counted once, and a Codex call that is logged both as a response item and as an MCP event is counted once. To recount Claude transcripts, run `mise run plane:recount -- ~/.claude/projects/*/*.jsonl`.
