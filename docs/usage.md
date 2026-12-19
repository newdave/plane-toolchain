# Usage walkthroughs

These walkthroughs run the verbs in order in a project that has the integration installed. Each step shows the shell form and the call an agent makes through the local MCP facade. The shell form is `bash .plane/plane.sh cli <group> <action> ...`. The MCP form is a call to one of the tools `task`, `page`, `comment`, `relation`, `project`, `module`, `intake` or `raw`, with an `action` and an `arguments` object. Examples use the task identifiers `ABC-12` and `ABC-20`, the Page id `YOUR_PAGE_UUID` and the comment id `YOUR_COMMENT_UUID`. The configured project is the default for every verb; add `--project YOUR_PROJECT_UUID` in the shell, or `project` in the arguments, to read another one.

CLI flags and MCP argument names differ in places. The CLI uses `--md` and `--md-file` where the facade uses `markdown` or `body`, the CLI uses `--all` where the facade uses `complete`, and the CLI repeats `--option` where the facade takes an `options` list. Each section below uses the right name for each form. [CLI reference](cli.md) and [facade reference](facade.md) list every verb.

## Check the connection

Read one task with selected fields. This is the cheapest check that the key, the project and the launcher all work.

```sh
bash .plane/plane.sh cli task show ABC-12 --fields name,state,priority
```

```json
{"action": "show", "arguments": {"ref": "ABC-12", "fields": "name,state,priority"}}
```

Without `fields`, `task show` returns `id`, `name`, `state` and `priority`. `fields` takes a comma-separated string or, in the facade, a list of strings.

Read several tasks in one call by passing a list of up to 10 references. The result is `{"tasks": [...]}` in the order you asked, and a reference that is malformed or not found comes back as `{"ref", "error"}` without failing the others.

```sh
bash .plane/plane.sh cli task show ABC-12 ABC-13 ABC-14 --fields name,state
```

```json
{"action": "show", "arguments": {"ref": ["ABC-12", "ABC-13", "ABC-14"], "fields": ["name", "state"]}}
```

Read one section of a description by naming its heading. `section` returns that heading and its contents.

```sh
bash .plane/plane.sh cli task show ABC-12 --section Acceptance
```

```json
{"action": "show", "arguments": {"ref": "ABC-12", "section": "Acceptance"}}
```

To read the whole Markdown body, add `description` to `fields`. If a call fails, [troubleshooting](troubleshooting.md) lists the causes.

## Find work

`task list` returns one page. The result holds `results` and `total_count`, plus `next_cursor` only when another page exists.

```sh
bash .plane/plane.sh cli task list --per-page 20 --fields name,state,priority
```

```json
{"action": "list", "arguments": {"per_page": 20, "fields": "name,state,priority"}}
```

Pass `next_cursor` back as `cursor` (`--cursor` in the shell) to read the next page, and stop when a result has no `next_cursor`.

To read every row in one call, use `--all` in the shell or `"complete": true` in the facade. The result is then a plain list of rows with no `total_count`. Filter on the server with `pql` before you page, because a filtered list is shorter than a full one.

```sh
bash .plane/plane.sh cli task list --all --pql 'stateGroup IN openStates()' --fields name,state
```

```json
{"action": "list", "arguments": {"complete": true, "pql": "stateGroup IN openStates()", "fields": "name,state"}}
```

`task count` takes a PQL expression and returns a count, so you never list and count locally. `group_by` (`--group-by` in the shell) groups the count. It accepts `state_id`, `state__group`, `priority`, `project_id`, `type_id`, `labels__id`, `assignees__id`, `issue_module__module_id`, `release_work_items__release_id`, `cycle_id`, `milestone_id`, `created_by`, `target_date` and `start_date`. The name `state` means `state_id`. Any other value is refused before a request is sent, and the error lists the accepted values.

```sh
bash .plane/plane.sh cli task count --pql 'stateGroup IN openStates()'
```

```json
{"action": "count", "arguments": {"pql": "stateGroup IN openStates()"}}
```

`task search` matches task names only and returns a few results. Use it to check for an existing task before you create one.

```sh
bash .plane/plane.sh cli task search "login timeout"
```

```json
{"action": "search", "arguments": {"query": "login timeout"}}
```

`comment list`, `module tasks` and `intake list` page in the same way.

### Look up history, types and query syntax

`task history` shows what changed on one task and who changed it. `task types` lists the project's work item types. `task pql` returns the PQL quick reference, which helps when Plane rejects a query. Ask for `full` only when the brief reference is not enough.

```sh
bash .plane/plane.sh cli task history ABC-12 --per-page 20
bash .plane/plane.sh cli task types
bash .plane/plane.sh cli task pql
```

```json
{"action": "history", "arguments": {"ref": "ABC-12", "per_page": 20}}
{"action": "types", "arguments": {}}
{"action": "pql", "arguments": {"detail": "brief"}}
```

## Run a task through its lifecycle

The lifecycle verbs apply the state, date, comment and label rules in one call each, and each returns the stored values it confirmed. Do not read the task again after one. [Agent workflow](agent-workflow.md#task-lifecycle) explains when to use each verb.

### Create the task

A new task needs `name`, `priority` and a Markdown body in the required layout: `## Context`, `## Scope` and `## Acceptance`, with lists under Scope and Acceptance. Save the body in a file first.

```markdown
## Context

Sessions expire after 5 minutes instead of 30, so users lose unsaved work.

## Scope

- Read the timeout from the configuration instead of the constant.
- Leave the cookie format unchanged.

## Acceptance

- A session stays valid for 30 minutes of inactivity.
- A test covers the configured timeout.
```

```sh
bash .plane/plane.sh cli task create --name "Fix session timeout" --priority high --md-file task.md
```

```json
{"action": "create", "arguments": {"name": "Fix session timeout", "priority": "high", "markdown": "## Context\n\nSessions expire after 5 minutes instead of 30.\n\n## Scope\n\n- Read the timeout from the configuration.\n\n## Acceptance\n\n- A session stays valid for 30 minutes of inactivity."}}
```

`priority` is `urgent`, `high`, `medium` or `low`, never `none`. `task create` also takes `state`, `labels` (`--label`), `assignees` (`--assignee`), `module`, `parent` and `dependencies` (`--blocked-by`), so a task can be created in its final shape in one call. `start` (`--start`) starts the task as `task start` does and cannot be combined with `state`.

### Start it

```sh
bash .plane/plane.sh cli task start ABC-12
```

```json
{"action": "start", "arguments": {"ref": "ABC-12"}}
```

Start a task only when implementation or verification begins. `start` accepts a Markdown `comment`.

### Block it on a decision

The project needs an `awaiting-decision` label before the first block. The owner creates it once, as [project install](project-install.md#provisioning-the-awaiting-decision-label) describes.

Blocking posts your question and at least two options as a comment, adds the `awaiting-decision` label and moves the task out of In Progress. Pass `keep_active` (`--keep-active`) only when other work on the task continues.

```sh
bash .plane/plane.sh cli task block ABC-12 --question "Keep the cookie format?" --option "Keep it" --option "Change it"
```

```json
{"action": "block", "arguments": {"ref": "ABC-12", "question": "Keep the cookie format?", "options": ["Keep it", "Change it"]}}
```

### Unblock it

When the owner has answered, `unblock` removes the label. The optional `comment` records the answer. It does not change the state, so run `task start` when work resumes, unless the task stayed In Progress through `keep_active`.

```sh
bash .plane/plane.sh cli task unblock ABC-12 --comment "Owner chose to keep the cookie format."
```

```json
{"action": "unblock", "arguments": {"ref": "ABC-12", "comment": "Owner chose to keep the cookie format."}}
```

### Finish it with evidence and a release link

Finish as soon as the acceptance criteria are met and the code change is committed. Do not wait for the merge. `release` names the open task that owns the next release; the facade links it as blocked by the finished task and never starts it. `comment` is posted once, after the change is verified.

```sh
bash .plane/plane.sh cli task finish ABC-12 --done --release ABC-20 --comment "Committed in 3f2a91c. The timeout test passes."
```

```json
{"action": "finish", "arguments": {"ref": "ABC-12", "done": true, "release": "ABC-20", "comment": "Committed in 3f2a91c. The timeout test passes."}}
```

When `finish` gets `release` and `comment` together, it links the release task, then changes the state, then posts the comment. If the result has `comment_error`, the state change already happened. Call the verb again with the same `comment` to post only the comment. `release` needs `done`, and the verb refuses it without. A committed change must not keep its task In Progress to wait for a release.

To act on a task you read earlier, pass its `updated_at` as `if_unchanged_since` (`--if-unchanged-since` in the shell). The verb then refuses before any write if someone changed the task in between.

### Archive or restore it

Archive a task only when the owner asks for that exact change. Plane archives only a completed or cancelled task. An archived task keeps its history and leaves the normal lists.

```sh
bash .plane/plane.sh cli task archive ABC-12 --destructive
bash .plane/plane.sh cli task archived --per-page 20
bash .plane/plane.sh cli task unarchive ABC-12
```

```json
{"action": "archive", "arguments": {"ref": "ABC-12", "destructive": true}}
{"action": "archived", "arguments": {"per_page": 20}}
{"action": "unarchive", "arguments": {"ref": "ABC-12"}}
```

## Work with Pages

Create a Page and attach it to a task in the same call. The CLI reads the body from `--md` or `--md-file`; the facade takes `body`.

```sh
bash .plane/plane.sh cli page create --name "Session timeout: design" --md-file design.md --task ABC-12
```

```json
{"action": "create", "arguments": {"name": "Session timeout: design", "body": "## Goal\n\nMake the timeout configurable.\n\n## Plan\n\nRead it from settings.", "task": "ABC-12"}}
```

If the result says `attached` is false, the Page exists but is not attached. Run `page link` with its id and never create the Page again.

Read one section of a Page with `page show`.

```sh
bash .plane/plane.sh cli page show YOUR_PAGE_UUID --section Plan
```

```json
{"action": "show", "arguments": {"page_id": "YOUR_PAGE_UUID", "section": "Plan"}}
```

Patch one section with `page patch`. It replaces only the named section and keeps the rest of the body. In the facade, `body` is the new section text.

```sh
bash .plane/plane.sh cli page patch YOUR_PAGE_UUID --section Plan --md "Read the timeout from settings and add a test."
```

```json
{"action": "patch", "arguments": {"page_id": "YOUR_PAGE_UUID", "section": "Plan", "body": "Read the timeout from settings and add a test."}}
```

Append a new level-2 section with `--append-section` in the shell or `append_section` in the facade, in place of `section`.

```sh
bash .plane/plane.sh cli page patch YOUR_PAGE_UUID --append-section "Open questions" --md "Does the mobile client cache the old value?"
```

A conflict means someone else changed the Page after your patch read it. The verb refuses and writes nothing. Read the Page again with `page show` and redo your edit on top of the new body. A replacement of a task description section with `task update` behaves the same way.

## Comments and relations

Add a comment to a task. `comment add` returns the stored comment, so you do not read it back.

```sh
bash .plane/plane.sh cli comment add ABC-12 --md "Reproduced on the staging build."
```

```json
{"action": "add", "arguments": {"ref": "ABC-12", "body": "Reproduced on the staging build."}}
```

Show one comment, then replace its text. `comment show` returns `id`, `comment`, `created_at` and `author`. `comment update` refuses HTML and returns `id` and `updated_at` after it checks the stored text.

```sh
bash .plane/plane.sh cli comment show ABC-12 YOUR_COMMENT_UUID
bash .plane/plane.sh cli comment update ABC-12 YOUR_COMMENT_UUID --md "Reproduced on the staging and production builds."
```

```json
{"action": "show", "arguments": {"ref": "ABC-12", "comment_id": "YOUR_COMMENT_UUID"}}
{"action": "update", "arguments": {"ref": "ABC-12", "comment_id": "YOUR_COMMENT_UUID", "body": "Reproduced on the staging and production builds."}}
```

A comment that belongs to another task is reported as not found on this task.

Record a dependency with a `blocked_by` relation from the dependent task to its prerequisite. `blocked_by` is the default type. Text in a description does not create a dependency.

```sh
bash .plane/plane.sh cli relation add ABC-13 ABC-12 --type blocked_by
```

```json
{"action": "add", "arguments": {"ref": "ABC-13", "others": ["ABC-12"], "type": "blocked_by"}}
```

To add many relations, write a plan file that lists each pair. The verb checks the pairs for cycles. It writes nothing until you apply.

```json
[{"blocked": "ABC-13", "blocker": "ABC-12"}, {"blocked": "ABC-14", "blocker": "ABC-13"}]
```

```sh
bash .plane/plane.sh cli relation plan plan.json
bash .plane/plane.sh cli relation plan plan.json --apply
```

```json
{"action": "plan", "arguments": {"pairs": [{"blocked": "ABC-13", "blocker": "ABC-12"}, {"blocked": "ABC-14", "blocker": "ABC-13"}]}}
```

Add `"apply": true` to the arguments to write the plan.

## Intake

Intake holds requests that nobody has approved. List the queue, read one item and submit a new one. The `status` filter takes `pending`, `declined`, `snoozed`, `accepted` or `duplicate`.

```sh
bash .plane/plane.sh cli intake list --status pending
bash .plane/plane.sh cli intake show ABC-30
bash .plane/plane.sh cli intake add --name "Add CSV export" --priority low --md-file request.md
```

```json
{"action": "list", "arguments": {"status": "pending"}}
{"action": "show", "arguments": {"ref": "ABC-30"}}
{"action": "add", "arguments": {"name": "Add CSV export", "priority": "low", "markdown": "## Context\n\nUsers ask for CSV export.\n\n## Scope\n\n- Export the report table.\n\n## Acceptance\n\n- A CSV file downloads from the report page."}}
```

`intake add` refuses when a task or a pending item has a matching name, and it names the match. Read the match first, and pass `force` (`--force`) only when your request really differs. An Intake item is not approval, so do not start the work.

Accepting, declining, snoozing, marking as a duplicate and deleting an item are refused unless the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in `config/local.env`. [Safety model](safety-model.md) explains the switch and the other guards.

## Use a hosted action without a verb

The facade's `raw` tool reaches hosted actions that have no verb. It takes the hosted tool, the action and its arguments, and it uses the configured project when the action needs one. This call lists the project's cycles.

```json
{"tool": "cycle", "action": "list", "arguments": {}}
```

`raw` refuses an action that a verb covers and names the verb. [The raw tool](facade.md#the-raw-tool) lists its other rules. The CLI has no `raw` command.

## Discover arguments with help

The facade lists only action names, so ask for an action's arguments before you first use it. Every tool accepts the action `help`, with the action's name as the argument. The facade answers locally and makes no request to Plane ([decision 0011](decisions/0011-progressive-disclosure-of-facade-arguments.md)).

```json
{"action": "help", "arguments": {"action": "finish"}}
```

The reply is the notes that apply to every action of the tool, then one line such as `finish(ref, done?, release?, comment?, if_unchanged_since?)`. An argument followed by `?` is optional. Call `help` with no `arguments` to see every action of the tool; for `task` that reply is several kilobytes, so ask for one action when you can.

In the shell, ask a verb for its flags.

```sh
bash .plane/plane.sh cli task finish --help
```

An unknown action or argument is refused with a message that ends with `see help`. The call changes nothing.

## Related

- [Agent workflow](agent-workflow.md)
- [CLI reference](cli.md)
- [Facade reference](facade.md)
- [Safety model](safety-model.md)
- [Combined verbs](combined-verbs.md)
