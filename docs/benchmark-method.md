# Benchmark method

This page describes how the `measure` and `measure --write` benchmarks work, in enough detail that a third party can repeat a run, rebuild a published report from its recorded calls and check every figure in it. It describes the code as it is in the revision you check out, so when this page and a published result disagree, read the revision named with the result. The command options are listed in the [CLI guide](cli.md#measurement); this page explains what those options do to the numbers.

Nothing here needs a private project identifier, endpoint or key. Where a step needs one, this page names its role, such as "the benchmark project" or "the Plane API key", and never a value.

## What is measured

There are two benchmarks.

The read benchmark, `measure` without `--write`, is read-only. It sizes the results of a few typical reads in bytes, wide against lean, and the hypothetical size of some write requests. It sends no write.

The write benchmark, `measure --write`, compares three ways of doing the same jobs against one Plane project:

- `facade` is the local MCP facade started over stdio through `templates/project/plane.sh mcp`. Each call is a facade tool call such as `task` with the action `start`.
- `expert` is a direct agent that talks to the hosted Plane MCP server and behaves like a careful expert. It sends sparse `fields` where the hosted action accepts them, uses state and label identifiers it cached during setup, and never reads an object again after writing it.
- `typical` is a direct agent that talks to the hosted Plane MCP server and behaves in an ordinary way. It sends no `fields`, looks up the states or the label before every change that needs one, reads a task before changing it and reads the object again after every write.

For each scenario the harness records every call the agent would make, with its exact request and response text, the time the call took and the number of the turn it belongs to. All later figures are computed from those recordings. Tokens are never measured during the run. They are counted afterwards, from the recorded text, which is why a report can be rebuilt from the recording alone.

## The read benchmark

The read benchmark is implemented in `src/plane_toolchain/measure.py`. Its figure is the size of a decoded result in bytes, which is the result serialised as compact JSON (no spaces after separators, non-ASCII characters kept) and encoded as UTF-8. It is not the size on the wire and it is not a token count. It needs `--project` and `--task`. A `Meter` wraps every call, refuses any action other than `list`, `retrieve`, `retrieve_by_identifier` and `count`, and adds up the result bytes, the number of requests and the time spent.

Each scenario runs a wide read and a lean read, each through its own meter, and reports `wide_bytes`, `lean_bytes` and `saved_percent`, which is `100 * (wide - lean) / wide` rounded to one decimal place and is `null` when there is no lean figure or the wide read returned nothing. The hosted requests are the following, where the project is the benchmark project and the task is the identifier given with `--task`.

- `high-priority tasks` lists the work items of the project with the hosted `workitem` tool and the action `list`, following every page, and keeps those whose priority is `high` locally (wide). The lean side sends the same list with the arguments `pql` set to `priority = "high"` and `fields` set to `id,sequence_id,name,state`.
- `totals by state` lists every work item (wide) against one `workitem` request with the action `count` and `group_by` set to `state_id` (lean).
- `resolve identifier` lists every work item and keeps the one with the task's sequence number (wide) against one `workitem` request with the action `retrieve_by_identifier`, the `workitem_identifier` set to the task and `fields` set to `id,sequence_id,name` (lean).
- `read state and name` retrieves the whole work item (wide) against the same retrieve with `fields` set to `name,state` (lean). It uses the identifier found by the previous lean resolution.
- `gate resolution` lists every work item with `fields` set to `id,sequence_id` (wide) against one `retrieve_by_identifier` whose `fields` are the gate fields of the pull request check (lean).
- With `--page`, `Page read` compares the hosted `page` retrieve with the facade's `page show` result, and `Page section update request` compares the size of a whole-body hosted `page` update, built locally by replacing the first paragraph under the first heading, with the size of a facade `page patch` of the Page's largest section. Neither request is sent. With `--page` and `--child-page`, `plan section` compares retrieving the whole Page with retrieving the child Page.
- With `--page`, two `session total` rows add up a fixed four-step script (start a task, read its acceptance, patch a Page section, finish the task) from payload sizes, once with the schemas loaded at the start and once with them loaded on demand. No write is sent. An update response is taken to be the size of the retrieve result it replaces.
- The baseline rows are `hosted tool schemas` (the hosted `tools/list` result against the facade's own listing, built offline), `plane-tasks skill` (the size of `templates/project/skills/plane-tasks/SKILL.md` in the checkout), `facade instructions` and `task create request` (a fixed example request, sent nowhere).

The read benchmark requests nothing from an LLM provider.

## The write benchmark in outline

A run creates its own test objects, measures, deletes what it can and prints a Markdown report. Its parts are:

1. A preflight reads the project's states and labels and refuses to start unless the project has states in the groups `backlog`, `started` and `completed` and a label named `awaiting-decision`. The preflight is retried twice, after 20 seconds each, and its calls are not recorded.
2. The harness estimates the number of calls by running every script against a dry in-memory backend, and prints `Estimated N hosted-bound calls, about M minutes.` to standard error, where M is `N * (pause + 1) / 60` rounded down.
3. It opens one hosted MCP session (used by both direct profiles and by the cleanup) and starts the facade over stdio. For each repetition and in the order `facade`, `expert`, `typical`, it runs a fresh setup and every scenario, then deletes what that path created.
4. It writes the private ledger and the `.runs.json` file, then builds the report. Building the report replays the direct responses through tokenade, counts tokens and renders the tables.

The paths run one after another, never at the same time. The facade and the direct paths share one local rate budget, described under [Pacing and rate limits](#pacing-and-rate-limits).

### Requirements for repeating a run

- A Plane project, the benchmark project, in which the benchmark may create and delete tasks and modules and create Pages. Use a project you do not mind filling with test objects. Pages are created private and are never deleted.
- The project must have at least one state in each of the groups `backlog`, `started` and `completed`, and a label named `awaiting-decision`.
- For the scenarios `label_name_cold`, `label_name_warm` and `workflow_task_setup` the project needs at least one further label with any other name. Without one, those scenarios are skipped and counted. The first label that is not `awaiting-decision` in the project's label list is the one used, and it is added to and removed from tasks. Its name appears in the recorded requests.
- The scenarios `assignee_cold`, `assignee_warm` and `workflow_task_setup` need the Plane API key's member to be readable. They assign and unassign that member.
- If the project has a state in the group `unstarted`, the scenarios that move a task to a second state use it. Otherwise they use the `backlog` state. Which of the two was used is not printed in the report, but it can be read from the `.runs.json` file.
- The configured environment of the toolchain, with the connection settings and the Plane API key in the environment only. `--project` is merged into `PLANE_PROJECT` for the whole run, so the facade started by the harness and the direct paths all work in the same project.
- `tokenade` on the path for the `mcp-wrap` and `shell-wrap` variants. Without it the report lists them as unavailable.
- `ANTHROPIC_API_KEY` in the environment for exact token counts. Without it the report uses an estimate and says so.

The key, the workspace, the project and the endpoint stay in the environment. None of them is written to the report. The `.runs.json` file contains the recorded requests and responses, which include the project identifier and the object names, so treat it as private.

## Every request a run makes

### Request envelope

A recorded request is the JSON text `{"name": TOOL, "arguments": ARGUMENTS}` in compact form, with no spaces after separators and with non-ASCII characters escaped as `\uXXXX`, which is the default of `json.dumps`. This is the text that is counted as the request. It is not the full JSON-RPC message.

The direct paths build hosted arguments as `{"action": ACTION, "project_id": PROJECT, ...}`. The `typical` profile removes any `fields` argument from every call it sends. A few calls have no `project_id` because the hosted action takes none: `member` with the action `me`, `project` with the action `list`, and `workitem` with the action `search`.

The facade paths send `{"action": VERB, "arguments": {...}}` to one of the facade tools `task`, `page`, `comment`, `relation`, `module` or `raw`. The facade takes the project from its configuration, which is why its arguments carry no project.

### Requests the facade makes on its own

The benchmark records only the calls from its driver to its endpoint. A single facade call may make several hosted requests to Plane, for example to resolve a name, write and read back to verify. Those requests are not recorded, their sizes are not counted, and they are not turns for the agent. They do consume the shared rate budget, so they lengthen the facade's latency. The [facade reference](facade.md) and [decision 0007](decisions/0007-local-mcp-facade.md) describe what each verb does. A reader who needs the hosted request count of a facade verb should read that verb's code or watch the hosted server's logs. This benchmark does not measure it.

### Hosted calls in setup and cleanup

Setup runs once per repetition and path before any scenario. Its calls are recorded under the scenario name `setup` and reported in their own row, which the totals exclude.

1. The project's states are listed and its labels are listed. Through the facade this is the `raw` tool with the arguments `{"action": "list", "tool": "state" | "label", "arguments": {"project_id": PROJECT}}`. Direct, it is the hosted `state` or `label` tool with the action `list`. The harness keeps each state's identifier, name and group, the identifier of the `awaiting-decision` label, and the first other label's identifier and name.
2. A second task, the related task, is created with the body given under [Dataset](#dataset).
3. The large Page is created.
4. The authenticated member is read: the facade `task` verb `me`, or the hosted `member` tool with the action `me`. If this fails the harness carries on without a member.

Some scenarios also run unmeasured preparation inside the scenario. These calls are recorded under `setup` as well, and the scenario's own figures leave them out. They are the creation of a fresh task for `workflow_task_finish` and the attachment of the large Page to the task before `page_attached_cold`.

Cleanup runs after each path and once more at the end of the run. For every task and module the ledger lists as not yet cleaned, it sends a hosted `delete` (`workitem` or `module`, with `project_id` and the object's identifier) and then a hosted `retrieve` of the same object, with `fields` set to `id` for work items. Only an answer that the object is not found (HTTP 404, "not found", "does not exist", or the 403 "permission to view" that Plane returns for a deleted work item) counts as a verified deletion. Each of these calls is preceded by a wait of `--pause` seconds. Cleanup calls are not recorded in `.runs.json`.

### Requests of each scenario

The scenarios are executed in this order. Each is described by the call or calls it makes through each path. "Retrieve" means the hosted action `retrieve` on the object, "list the states" means the hosted `state` tool with the action `list`, and "list the labels" likewise. A call marked "typical only" is not made by the expert profile.

A scenario is skipped, and counted, when a key it needs is missing from the setup, for example when `task_create` failed and a scenario needs the task. A scenario whose script fails is counted as failed, and none of its figures enter the report.

**Single verbs on a task**

- `task_create`. Facade: `task create` with a name, the priority `low` and the Markdown task body. Direct: `workitem create` with the same name and priority and the body converted to HTML in the `description_html` argument. Typical only: a retrieve of the new task.
- `task_edit`. Facade: `task update` with the `ref`, `section` set to `Scope` and the Markdown for that section. Direct: a retrieve of the task with `fields` set to `description_html` (the typical profile sends no `fields`), then a `workitem update` that sends the whole body as HTML with the Scope section replaced. Typical only: a retrieve after the update.
- `task_comment`. Facade: `comment add` with the `ref` and a Markdown body. Direct: `workitem_comment create` with `comment_html`. Typical only: `workitem_comment list`.
- `task_status`. Facade: `task start`. Direct: a `workitem update` with the identifier of the `started` state. Typical only: a retrieve of the task and a state list first, issued together in one turn, and a retrieve after the update. The expert uses the cached state identifier.
- `task_state_update`. As `task_status`, but the facade sends `task update` with the identifier of the alternate state, and the direct paths update the task to that state.
- `task_show`. Facade: `task show`. Expert: `workitem retrieve` with `fields` set to `id,name,state,priority`. Typical: `workitem retrieve` with no `fields`.
- `task_list_pql`. Facade and direct: a list with `pql` set to `priority = "low"`, `fields` set to `id,name` and `per_page` set to 10. The typical profile omits `fields`.
- `task_count`. Facade `task count` and hosted `workitem count`, each with `group_by` set to `state_id`.
- `task_start`. Facade: `task start`. Direct: as `task_status`, and the update also sets `start_date` to today's date.
- `task_pause`. Facade: `task pause` with the three texts `Benchmark step`, `Next step` and `Continue`. Direct: a work-item retrieve (typical only), the `backlog` state (looked up by the typical profile), `workitem_comment list` (typical only), a `workitem_comment create` with a small HTML list of the three texts, a `workitem update` to the `backlog` state, and a retrieve afterwards (typical only).
- `task_block`. Facade: `task block` with a question and two options. Direct: a work-item retrieve (typical only), a label list and a state list (typical only), a comment holding the question and options as HTML, a `workitem manage_label` with `add_label_id` set to the `awaiting-decision` label, a `workitem update` to the `backlog` state, and a retrieve afterwards (typical only).
- `task_unblock`. Facade: `task unblock`. Direct: a work-item retrieve (typical only), a label list (typical only), `workitem manage_label` with `remove_label_id`, and a retrieve afterwards (typical only).
- `task_finish`. Facade: `task finish` with `done` set to true. Direct: a retrieve and a state list issued together (typical only), then a `workitem update` that sets `state` to the `completed` state and `target_date` to today, then a retrieve (typical only).
- `relation_add`. Facade: `relation add` with the task, the related task and the type `blocked_by`. Direct: a retrieve of the related task (typical only), `workitem_relation create` with `workitem_ids` set to the related task and `relation_type` set to `blocked_by`, and `workitem_relation list` (typical only).

**Pages**

- `page_create`. Facade: `page create` with a name and a Markdown body. Direct: `page create` with `access` set to 1 and the body as HTML. Typical only: a retrieve of the Page.
- `page_edit` and `page_edit_large`. Facade: `page patch` with `section` set to `Findings` and a replacement list. Direct: a `page retrieve`, then a `page update` that sends the whole body as HTML with the Findings text replaced, then a retrieve (typical only). The first works on the small Page and the second on the large Page.

**Modules**

- `module_create`. Facade and direct: `module create` with a name, a description and the status `planned`. Typical only: a retrieve.
- `module_edit` and `module_status`. Facade: `module update` with a new description, or with the status `in-progress`. Direct: a module retrieve (typical only), `module update` and a retrieve afterwards (typical only).
- `module_add_task`. Facade: `module add` with the module and a list holding the task. Direct: `module manage_workitems` with `add_ids` set to the task, then `module list_workitems` (typical only).

**An expected error**

- `invalid_pql`. The same list call as `task_list_pql`, but with the deliberately invalid query `this is ((not valid`. The call is expected to fail. Its error text is the thing measured, and it is never counted as a failure. The report counts it under `expected errors`.

**Workflow scenarios**

- `workflow_task_setup`. Facade: first `task create` with the labels, the assignee `me` and `start` set to true, in one call. If the running facade refuses those arguments before acting, the refused call is dropped from the figures and the same work is done with `task create`, a `task update` that adds the label and assigns, and `task start`. Direct: `workitem create`, then `workitem manage_label` to add the label, `workitem manage_assignee` with `add_user_id` set to the member, and a `workitem update` that sets the `started` state and today's `start_date`. The typical profile also retrieves the task before each change, looks up the label and the member, and retrieves again after each write.
- `workflow_task_finish`. The harness first creates a task of its own, as unmeasured preparation. Facade: `task finish` with `done` and an evidence `comment` in one call, falling back to `comment add` followed by `task finish`, and followed by `task show` when the finish does not return the stored fields. Direct: a state list and retrieve (typical only), a `workitem_comment create` with the evidence as HTML, a `workitem update` with the `completed` state and `target_date`, and a final check, which is a retrieve with `fields` set to `id,state,target_date` for the expert, or a retrieve and a comment list for the typical profile.
- `workflow_page_for_task`. Facade: `page create` with the Markdown body and a `task`, in one call, falling back to `page create` and `page link`. Direct: `page create`, a retrieve (typical only), `page attach_to_workitem` and `page list_workitem_pages` (typical only).

**The newer verbs, each cold and then warm**

Each of the following twelve is run as two scenarios named `<verb>_cold` and `<verb>_warm`. The warm scenario repeats the same work straight afterwards. Before the cold one, the harness stops the facade and starts it again, so that the facade's name cache of states, labels and members is empty. Direct paths have no cache and are not restarted.

- `search`. Facade: `task search` with the run token as the query. Direct: `workitem search` with the same query and no `project_id`.
- `module_tasks`. Facade: `module tasks`. Expert: `module list_workitems` with `fields` set to `id,name,state`, `expand` set to `state` and `per_page` set to 100. Typical: `module list_workitems` with no extras.
- `projects`. Facade: `task projects`. Direct: `project list`.
- `states`, `labels`, `members`. Facade: `task states`, `task labels`, `task members`. Direct: the `state` and `label` tools with the action `list`, and `member` with the action `list_project`.
- `task_me`. Facade: `task me`. Direct: `member me`.
- `parent`. A child task is created with the related task as its parent, its parent is cleared, and the parent is set again. Facade: `task create` with `parent`, then `task update` with `clear_parent` and then with `parent`. Direct: `workitem create` with `parent`, then two `workitem update` calls, with `parent` set to null and to the related task. The typical profile retrieves after each write.
- `state_name`. The task is moved to the `started` state and then to the alternate state. Facade: `task update` with `state` set to the state's name. Direct: the same moves with state identifiers, the typical profile looking up the task and the states first and retrieving afterwards.
- `label_name`. The first label that is not `awaiting-decision` is added and removed. Facade: `task update` with `add_label` and then `remove_label` by name. Direct: `workitem manage_label` with `add_label_id` and then `remove_label_id`. The typical profile looks up the task and the label list before each and retrieves afterwards.
- `assignee`. Facade: `task update` with `assign` set to `me` and then `unassign` set to `me`. Direct: `workitem manage_assignee` with `add_user_id` and then `remove_user_id`, with the member's identifier. The typical profile also reads the member with `member me` and the task before each, and retrieves afterwards.
- `page_attached`. Unmeasured preparation attaches the large Page to the task. Facade: `page attached` with the task. Direct: `page list_workitem_pages` with the task.

### Requests to an LLM provider

Running the scenarios makes no request to an LLM provider. The only requests to one are the token-counting requests made when the report is built, and they are made only when `ANTHROPIC_API_KEY` is present in the environment.

- **Endpoint.** `POST https://api.anthropic.com/v1/messages/count_tokens`.
- **Headers.** `x-api-key` set to the key, `anthropic-version` set to `2023-06-01`, and a JSON body. The timeout is 60 seconds. A failed request is not retried and fails the report step, so the run can be repeated with `--from-runs`.
- **Model.** The model named by `--count-model`. If that option is absent, the environment variable `ANTHROPIC_COUNT_MODEL`, and if that is absent too, `claude-sonnet-5-5`. The environment variable is read only for a live run. A `--from-runs` rebuild uses `--count-model` or the default, so pass `--count-model` explicitly when you rebuild a report that used another model.
- **Body.** `{"model": MODEL, "messages": [{"role": "user", "content": TEXT}]}`. There is no system prompt and no tool definition. Every text is sent as the content of one user message.
- **Baseline.** At the start the counter sends the one-character text `.` and remembers its token count. The count of every other text is its reported `input_tokens` minus that baseline, and never below zero. This removes the fixed cost of the message framing.
- **Texts.** Each distinct text is counted once, and the answer is kept by the SHA-256 of the text. The texts are every recorded request (the compact JSON above), every recorded response exactly as the endpoint returned it, for the direct paths the `mcp-wrap` and `shell-wrap` versions of every response, the folding recovery command `tokenade expand-ref 0123456789ab --raw`, and for the fixed costs the compact JSON of the facade's and the hosted server's tool list, of the tools each path uses, the two servers' instructions text and the contents of `templates/project/skills/plane-tasks/SKILL.md` in the checkout used for the report.

Because the texts are real responses, they contain what the project returned for the scenarios, including the names and identifiers of the test objects, the project's state and label names, the list of the project's members when `members` runs, and the workspace's projects when `projects` runs. Count only with a key you are willing to send that content to, or leave `ANTHROPIC_API_KEY` unset.

Without the key, the counter is an estimate: the number of UTF-8 bytes of the text divided by four, rounded up. The report names which counter it used on its second line.

## Dataset

The dataset is what the scenarios create and read. Every object the harness creates has a name of the form `[PTC-264 test] RUN PROFILE REP KIND`, where RUN is a random six-character hexadecimal run token, PROFILE is `facade`, `expert` or `typical`, REP is the repetition number starting at 1, and KIND is a fixed word such as `task`, `related task`, `large page`, `module`, `child task`, `workflow task`, `workflow setup task` or `workflow page`. The run token is also the query of the `search` scenarios.

- **Task body.** Every created task has the priority `low` and this Markdown description, which is converted to HTML for the direct paths. It is 336 bytes of Markdown and 394 bytes of HTML.

  ```markdown
  ## Context

  Benchmark task for the facade versus direct MCP token comparison. It is deleted after the run.

  ## Scope

  - Create a task through one access path.
  - Edit one section, add a comment and change its state.

  ## Acceptance

  - Every write returns a stored object.
  - The benchmark records request and response sizes for each call.
  ```

- **Edited Scope section.** `task_edit` replaces the two-item Scope list with a three-item list that begins `- Create a task through one access path.` and ends `- Add a comment and move the task to a started state.`.
- **Comments.** The comment of `task_comment` is a single sentence with one bold word. The evidence comment of `workflow_task_finish` is a sentence followed by a two-item list. The pause comment is a three-item HTML list, and the block comment is a bold question followed by a two-item list with the options `Option A` and `Option B`.
- **Small Page.** Used by `page_create`, `page_edit`, `workflow_page_for_task`. It has the sections `Purpose`, `Method` (a two-item list) and `Findings`, whose text is `Not measured yet.`. It is 197 bytes of Markdown and 240 bytes of HTML.
- **Large Page.** Created in setup and used by `page_edit_large` and `page_attached`. It has twelve sections named `Section 00` to `Section 11`. Each section holds the same sentence of planning prose, which is 226 bytes, and two list items that name the section. The last section is `Findings` with the text `Not measured yet.`. The body is 3,647 bytes of Markdown and 4,005 bytes of HTML, so it is about four kilobytes. The edit replaces the Findings text with a two-item list.
- **Modules.** A module is created with the status `planned` and a one-sentence description, then edited with another one-sentence description, then given the status `in-progress`.
- **Relations.** The task is made blocked by the related task, which is the second task created in setup.
- **State and label data.** The project's own states, labels and members are read, not created. The scenarios `states`, `labels`, `members` and `projects` return whatever the project and workspace hold, so the size of those responses depends on them. Compare such figures only between runs on equivalent projects.

### Building an equivalent project

1. Create a project in a Plane workspace you control, with the default states. Check that it has states in the groups `backlog`, `unstarted`, `started` and `completed`. The default Plane states have all four. The benchmark works without `unstarted`.
2. Add a label named `awaiting-decision` and at least one other label, for example `benchmark`. The name of the other label becomes part of recorded requests, so use a short one when you compare token counts with a published result.
3. Make the member that owns the API key a member of the project.
4. Leave the project empty of other tasks if you want the `task_list_pql`, `task_count` and `search` figures to be comparable, because the responses of those scenarios depend on what the project contains. Before each repetition the benchmark's own objects are the only ones carrying the `[PTC-264 test]` prefix, and it deletes tasks and modules after each path, so the project returns to its earlier content apart from the Pages.
5. Give the key access to the workspace and project, and set the connection settings in the environment as described in [configuration](configuration.md). The workspace slug and the key name the project's role only. Do not write them into the report.

## How each figure is computed

All figures come from the recorded calls. A rebuilt report computes the same figures from the same file, except that tokenade-dependent columns depend on the installed tokenade version and token columns depend on the counter.

### Per call

For every call the harness stores the scenario, the tool, the action, the request text, the response text, the seconds the call took, the turn number, whether it failed, whether the failure was expected, whether it was a write and the list of values that a later step needs from the response.

- **Seconds** is the time from just before the call is sent to just after the response arrives, taken with a monotonic clock. It leaves out the pause before the call. For the facade it includes the facade's own waits and all its hosted requests. For the direct paths it includes any wait for the local rate budget.
- **Turn.** A turn is one round in which the agent sends calls and reads their results. Each recorded call starts a new turn, except that calls issued together inside a batch share the turn of the first one. Turns restart from zero for every scenario. In the scripts, a batch is a lookup that independent calls share, such as a work-item retrieve and a state list issued before a status change.
- **Values a later step needs.** Calls that return an identifier or a text a later step uses record those values, for example the identifier of a new object, the state identifier picked from a state list, or the sentence of the Scope section for `task_edit`. They are used for the folding charge below.

### Tokens

For one call and one variant, tokens are the count of the request text plus the count of the text the agent sees as the response. A scenario's tokens in one repetition are the sum over its calls. Counts come from the counter described in [Requests to an LLM provider](#requests-to-an-llm-provider).

The variants are:

- `native`, the hosted server's response text exactly as recorded. The facade only has this variant.
- `mcp-wrap`. Each direct response is sent through a replay server that is wrapped by `tokenade mcp-wrap`, and the text that a client receives is stored. The replay server is `python -I -m plane_toolchain.measure_replay serve FILE` and returns the recorded responses by index.
- `shell-wrap`. Each direct response is written to a file, and the command `python -I -m plane_toolchain.measure_replay cat FILE` is run under `tokenade wrap`, and its standard output is stored.

The tokenade variants are computed when the report is built, not during the live run, so they cost no hosted requests. If tokenade is not installed, they are left out and listed as unavailable. The output depends on the tokenade version, so record it with any published result.

### Folding charge (`folding hid values`)

For each call and variant, each value that a later step needs is searched for in the text the agent sees. When a value is missing from it, as when tokenade has folded it away, the agent must recover it. The harness charges one more call, one more turn, the tokens of the recovery command `tokenade expand-ref 0123456789ab --raw` and the tokens of the original recorded response. The column `folding hid values` is the median over repetitions of the number of such charges. It is also nonzero for `native` if a response lacks a value that the script needed, which would indicate a response that did not return what was expected.

### Calls and turns

For one repetition, `calls` is the number of recorded calls in the scenario plus the folding charges, and `turns` is the highest turn number in the scenario plus the folding charges. The table shows the median of each over the repetitions. A median of an even number of repetitions can end in `.5`.

The `calls` column counts calls from the driver to its endpoint. It does not count the hosted requests the facade makes inside a call, the unmeasured preparation inside a scenario (which is recorded under `setup`), the retries of failed reads, or a combined facade call that was refused and replaced.

### Medians and ranges

The row of a scenario and path is built from every repetition in which the scenario did not fail. Its `reps` column is the number of repetitions used.

- `tokens median` is the median of the repetitions' token sums.
- `min` and `max` are the lowest and highest of those sums.
- `calls` and `turns` are medians, as above.
- `latency p50 s` is the median of the individual call times in seconds, pooled over all the calls of all the repetitions of the scenario. It is not the time of the whole scenario.

### Extra-turn cost

`extra-turn cost` is `max(turns - 1, 0) * --context-tokens`. It models that every turn after the first sends the whole conversation again as input. `--context-tokens` defaults to 20000. It is an assumption about the agent's conversation, not a measurement, and the harness never counts a real conversation.

`extra-turn cost cached` prices the same turns when the provider caches the conversation. One extra turn then costs `--context-tokens * ((1 - S) + S * P)` full-price input tokens, where S is `--cache-share` (the share of the re-sent conversation that is read from the prompt cache, default 0.9) and P is `--cache-price` (the price of a cache read as a fraction of the input price, default 0.1). With the defaults one extra turn costs `20000 * (0.1 + 0.09)`, which is 3800. The cached cost of a scenario is `max(turns - 1, 0)` times that figure. These defaults follow the published ratio of a cache read to normal input, one tenth, and are assumptions. They leave out the one-off cost of writing the cache, which is billed above the normal input price.

### Totals

The totals table has one row per path and sums the scenario medians for that path, leaving out the `setup` row. `scenarios` is the number of scenario rows that contributed. `tokens`, `calls`, `turns`, `extra-turn cost`, `extra-turn cost cached` and `folding hid values` are the sums of the rows' columns. `total with turns` is `tokens + extra-turn cost`, and `total with cached turns` is `tokens + extra-turn cost cached`. A sum of medians is not the median of a sum, and a path with fewer completed scenarios has a smaller total, so compare the `scenarios` column first.

### Fixed costs

The fixed-cost table has one row for the facade and one for the direct hosted server. `tools` is the number of tools in the listing taken at the start of the run. `whole tool list` is the token count of the compact JSON of that listing. `tools used` is the same for the tools the scenarios use (for the facade `task`, `comment`, `page`, `module`, `relation` and `raw`; for the hosted server `workitem`, `workitem_comment`, `workitem_relation`, `state`, `label`, `member`, `project`, `page` and `module`). `server instructions` is the token count of the instructions text returned when the session was initialised. `skill file` is the token count of `templates/project/skills/plane-tasks/SKILL.md` in the checkout used to build the report, and is the same on both rows. A rebuilt report reads the skill from the checkout it is run in, so rebuild with the same revision as the original.

### Failures table

The failures table is kept apart from the token figures. Per profile it gives the number of runs, the failed calls, the retried reads, the writes whose outcome is unknown, the transient `-32603` errors, the failed and the skipped scenarios and the expected errors. A failure is classed as transient when its text contains `-32603` or "internal error", and as rate limited when it contains `429` or "rate".

The cold and warm section and the "Facade workflow forms" section are built from the same rows. The first shows tokens, calls and the latency median for each verb and path side by side. The second says, for each combined facade call, whether every run used the combined call, whether every run fell back to separate calls, or whether the runs differed.

## Pacing and rate limits

- **Pause.** The harness waits `--pause` seconds before every call except the first call of each path and repetition. The pause is at least 10 seconds and defaults to 12. The wait is not part of a call's latency. Cleanup calls are paced the same way.
- **Shared rate budget.** Every hosted request passes a local sliding-window budget that is shared by all processes on the machine that use the same workspace. It allows 45 requests per 60 seconds unless `PLANE_RATE_BUDGET` sets a whole number from 1 to 60. The state is a file under the user's cache directory, keyed by a hash of the workspace. The facade's own hosted requests use the same budget, so a facade call that makes several requests may wait. Any HTTP 429 reported by the hosted server marks the budget as exhausted for a while. The budget counts only this machine, so other machines or clients using the same key are not counted. With the default pause the harness stays far below the limit by itself, and the budget matters when other processes use the key at the same time.
- **Retries.** A failed read is tried up to three times in total. The pause before the second try is twice the pause, and before the third it is three times the pause. Only the successful or last attempt is recorded, and earlier failures are counted in the failures table. A failed write is never retried, because its outcome is unknown. It is recorded as an uncertain write, the scenario is counted as failed and the run carries on. Retries raise the time of a scenario but not its token figures.
- **Order and caches.** Within a repetition, the scenarios run in the order given above, so a scenario can find the objects earlier ones left behind. Direct paths keep no cache between calls. The facade keeps a per-session name cache of states, labels and members. It is empty only at the start of the facade session and after the restart before each `_cold` scenario. The other facade scenarios therefore run with a cache that earlier scenarios may have filled.

## Assumptions and limits

- Tokens are counted on recorded text as if it were the text of a user message. They are not the tokens that a given agent would be billed for, because they leave out the system prompt, the tool definitions in the conversation and the model's output. The fixed-cost table gives the tool, instruction and skill sizes apart so they can be added by a reader who knows what their client loads.
- Agent behaviour is scripted. The expert and typical profiles are fixed scripts, not real agents, so the figures show what two plausible call patterns cost. A real agent may make more or fewer calls.
- The extra-turn cost and its cached form use assumed conversation size, cache share and cache price. They are not measurements, and the report says so.
- The comparison covers the facade of the revision under test. A facade without a combined verb falls back to separate calls, and the report says which form each run measured.
- The figures leave out the model's thinking and output tokens, the cost of the agent reading the skill, and the cost of the facade's own hosted requests, which are not recorded.
- Latency depends on the network, on Plane Cloud at the time, on the pause only through the rate budget, and on the facade's start-up. It is a median of single calls and is noisy. Treat it as indicative.
- Each scenario's token figure includes whatever the project returned. Results on projects of different content are comparable only for scenarios that read what the harness created.
- A run uses one project at one moment. Plane's behaviour can change between runs, and so can the sizes of responses.
- Results from three repetitions have wide ranges when a scenario varies, so read `min` and `max` together with the median.
- The harness never deletes Pages. It reports their number, and their identifiers are in the ledger for the owner to remove.

## Raw evidence

A run leaves two private files, both written with mode 0600 and both of which may contain object names and identifiers.

- **The ledger** lists every object name the run generated and every task, module and Page it created, each with its identifier and whether it has been cleaned up. By default it is a file named `plane-measure-RUN.json` in the system's temporary directory. Choose the location with `--ledger`. It is written as each object appears, so an interrupted run still has it. `measure --write --cleanup-ledger FILE` deletes what the ledger still lists as pending and prints the same counts as a run's cleanup section: the tasks and modules deleted and verified, those still present and the deletes that were refused.
- **The call record** is the file next to the ledger with the suffix `.runs.json`. It holds, for every path and repetition, every recorded call with its scenario, tool, action, request text, response text, seconds, turn, error flags, write flag and the values a later step needs, together with the failures, failed and skipped scenarios and which combined facade verbs were available. It also holds the facade's and the hosted server's tool listings and instructions, the cleanup counts, the number of Pages left and the run token. It is written before the report is built.
- **The run facts** are stored in the call record under `facts`, and the report prints them at its top. They are the toolchain version (from the installed package, or from `pyproject.toml` when the package is not installed), the Git commit (recorded only when the toolchain runs from the top of a Git checkout, so a release archive records none), the run date in UTC, the tokenade version (or none), whether tokens were counted with the token counting API or with the estimate, the resolved value of every option that changes a figure (`--repetitions`, `--pause`, `--context-tokens`, `--cache-share`, `--cache-price` and `--count-model`), and the command line built from those values. The command line is built from the options, not copied from the shell, so it holds the placeholder `PROJECT_UUID` instead of the project and leaves out file paths such as `--ledger` and `--launcher`. The run facts hold no key, workspace, project or endpoint. The rest of the call record still holds the recorded requests and responses, which contain identifiers, so the call record as a whole stays private.

The record does not hold the tokenade variants or the token counts, because both are recomputed when the report is built.

### Rebuilding a report

Run `measure --write` with `--from-runs` and no other option:

```sh
mise run plane:measure -- --project PROJECT_UUID --write \
  --from-runs plane-measure-RUN.runs.json
```

The rebuild takes `--pause`, `--context-tokens`, `--cache-share`, `--cache-price` and `--count-model` from the run facts, and the number of repetitions from the recorded calls, so with the same toolchain, tokenade and counter it prints the same report as the original run. An option given on the command line overrides the stored value, and the report then says which option was given, the value the run used and the value the report uses. The report also says when the rebuild counts tokens differently from the run, when the installed tokenade version differs, and when the toolchain version differs. `--repetitions` cannot change a rebuild, so a different value is reported and ignored.

A call record written before the run facts were added has no `facts` entry. The rebuild still reads it, uses the options given on the command line or their defaults, and the report says which facts the file does not hold.

The rebuild needs the same version of the toolchain, the same tokenade version (or none), `ANTHROPIC_API_KEY` for exact counts and the toolchain environment, and the report names any of these that differ from the run. It makes no tool call to Plane and creates and deletes nothing. The command line still opens its normal hosted session, which sends an MCP `initialize` and a `tools/list` request, so the environment must name a workspace and key that validate. `--from-runs` still needs `--project` and `--write` on the command line, and replaces a normal run.

The token columns of the rebuilt report equal the original only if the same counter and model were used, since the token counting service can change its tokenizer between models. Without a key, the estimate is exact and repeatable. For a check without the API, remove `ANTHROPIC_API_KEY` from the environment and compare calls, turns and the folding counts, which do not depend on the counter, and compare the rest against the estimate.

### What the report leaves out

The report prints only the run facts, fixed scenario names and numbers. It never prints an identifier, a name, the project, the workspace, the key or the endpoint, because it is meant to be published. The cleanup section lists only counts, the number of Pages left, the ledger's file path and the run token. Remove the ledger path before publishing if the path itself is private. The ledger and the call record are withheld for the same reason: they hold identifiers and the content of the project.

## Recording a published result

A published result should state what a reader needs to repeat it:

1. The release version of the toolchain, which is the `version` field of `pyproject.toml` and the tag `vX.Y.Z` of the release, and the Git revision of the checkout, from `git rev-parse HEAD`. The facade, the scenarios, the skill file and the report all come from that revision.
2. The exact command line, with the project and every option that affects figures (`--repetitions`, `--pause`, `--context-tokens`, `--cache-share`, `--cache-price`, `--count-model`), written with the placeholder `PROJECT_UUID`.
3. The counter used, as the report's second line gives it, and whether `ANTHROPIC_API_KEY` was set.
4. The tokenade version, when the `mcp-wrap` and `shell-wrap` variants are reported.
5. The date of the run and the kind of Plane (Plane Cloud, or a self-hosted version).
6. How the benchmark project was set up, if it differs from [the project described above](#building-an-equivalent-project).

The report's opening lines give the first four of these and the date of the run: the toolchain version and Git commit, the command line with `PROJECT_UUID`, the counter, the tokenade version and the run date. A person publishing a result adds only the kind of Plane and any difference in how the benchmark project was set up. A run from a release archive records no Git commit, so give the release tag `vX.Y.Z` that matches the recorded version.
