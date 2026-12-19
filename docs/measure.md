# The measure command

`measure` is the CLI command behind the published benchmark figures. This page lists its options, the scenarios it runs and how to read its report. [Benchmarks](benchmarks.md) holds the published figures, and the [benchmark method](benchmark-method.md) describes every request and calculation.

## Read-only measurement

The [benchmark method](benchmark-method.md) describes both benchmarks for independent verification, and the [published facade comparison](benchmarks.md) shows how to report results. Use the read-only measurement to compare compact payload sizes.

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

The skill baseline reads `skills/plane-tasks/SKILL.md` from this checkout. That is the file a client loads when the skill is invoked. The section files beside it load only when the agent reads one, so the row leaves them out. Record the Git revision with a published table so later skill edits stay distinguishable. Schema bytes describe the hosted listing and do not establish how many schema tokens a particular client loads into model context.

## Write benchmark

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
| `--ledger` | The private file described under [Failures and cleanup](#failures-and-cleanup). |
| `--count-model` | The model used for token counting. The default is `claude-sonnet-5-5`, or `ANTHROPIC_COUNT_MODEL`. |
| `--from-runs` | Rebuild the report from a saved `.runs.json` file. See [Failures and cleanup](#failures-and-cleanup). |
| `--cleanup-ledger` | Delete what a ledger file still lists as pending. See [Failures and cleanup](#failures-and-cleanup). |

The command prints an estimate of its running time to standard error before it creates anything. It first checks that the project has backlog, started and completed states and the `awaiting-decision` label. Three repetitions take well over an hour, because every call is paced.

### Paths and profiles

Each repetition runs the same scenarios through three paths: the facade over stdio (`facade`), a direct agent that behaves like an expert (`expert`) and a direct agent that behaves in a typical way (`typical`). The expert sends sparse `fields`, uses state and label UUIDs it cached during an unmeasured setup step and never re-reads after a write. The typical agent sends no `fields`, looks up the states or label before every change and re-reads the object after every write.

Each direct path is reported for three variants of the same recorded responses: `native` (what the hosted server returns), `mcp-wrap` (the responses as a client receives them through `tokenade mcp-wrap`) and `shell-wrap` (the output of a shell client run under `tokenade wrap`). The harness does not repeat hosted calls for the tokenade variants. It records each response once and replays it through tokenade, so the variants cost no extra hosted requests. If `tokenade` is not installed, the two tokenade variants are listed as unavailable.

### Scenarios

The nine writes of the first benchmark (task create, section edit, comment and status change; Page create and edit; module create, edit and status change) are joined by these scenarios.

- `task_state_update`, a plain state update, so that status changes are compared like for like with the facade's `task start`.
- Reads: `task_show`, `task_list_pql` and `task_count`.
- The lifecycle verbs: `task_start`, `task_pause`, `task_block`, `task_unblock` and `task_finish`.
- `relation_add` and `module_add_task`.
- `page_edit_large`, a Page of about four kilobytes.
- `invalid_pql`, whose error response is the thing measured and is never counted as a failure.

A scenario that depends on an object that failed to be created is skipped and counted.

### Workflow scenarios

Three scenarios measure whole jobs, so that combined calls show their savings. Every path runs them.

- `workflow_task_setup` creates a task and sets it up with a label, the authenticated member as assignee and a start.
- `workflow_task_finish` finishes a task with an evidence comment and checks that it finished. The harness creates a task of its own for it as unmeasured setup.
- `workflow_page_for_task` creates a Page and links it to a task.

The expert and typical direct paths use separate hosted calls, the typical one with its usual lookups and re-reads. The facade first tries the combined form: `task create` with the label, assignee and `start`, `task finish` with an evidence `comment`, and `page create` with a `task`. Those combined arguments may not exist in the running facade, so the harness decides at run time. If the facade refuses the arguments before acting, the harness drops that refused call from the figures, remembers the answer for the rest of the run and does the same work with separate calls. Those are `task create`, one `task update` that adds the label and assigns, and `task start`; or `comment add`, `task finish` and a `task show` to check the result; or `page create` followed by `page link`. A `task finish` that returns the stored fields counts as checked and needs no `task show`. Any other failure of a combined call is an uncertain write and fails the scenario as usual.

The report has a section named "Facade workflow forms" that states, for each combined call, whether the runs measured the combined call, the separate calls or a mixture, so figures from a facade with and without the combined verbs are not confused. The setup scenario is skipped when the project has no label other than `awaiting-decision` or the current member cannot be read, and the Page scenario is skipped when no task was created. Everything these scenarios create is recorded in the ledger. Tasks are deleted and verified like the others, and Pages are never deleted, only counted.

### Newer verbs, cold and warm

Twelve further scenarios cover the verbs that shipped after the first benchmark.

- `search` (task search), `module_tasks`, `projects`, `states`, `labels`, `members` and `task_me` (the current member).
- `parent`, a task created with a parent, then its parent cleared and set again.
- `state_name`, a state set by name and then by name again.
- `label_name`, a label other than `awaiting-decision` added and removed by name, because the facade leaves that label to `task block` and `task unblock`.
- `assignee`, the authenticated member assigned and unassigned.
- `page_attached`, the Pages attached to a task.

Each one is measured through the facade verb and through the equivalent direct hosted calls, with sparse `fields` wherever the hosted action accepts them. The typical profile still sends none and reads before and after every write. Each verb is run twice and appears as two scenarios, `<verb>_cold` and `<verb>_warm`. Before every cold scenario the harness restarts the facade, so its per-session name cache of states, labels and members is empty, and the warm scenario then repeats the same work in that same session with the cache filled. Direct calls keep no cache, so their cold and warm figures only show how much a repeat varies.

The report lists these rows in the scenario table and again in a section named "Newer verbs, cold and warm name cache", which puts the cold and warm tokens, calls and latency side by side for each verb and path. A warm scenario is skipped when its cold scenario failed. The `label_name` scenarios need the project to have a label other than `awaiting-decision`, the `assignee` scenarios need the current member to be readable and the `page_attached` scenarios need the task and the large Page. They are skipped and counted when those are missing. The harness attaches the large Page to the task as unmeasured setup, so the attached read has a result to return. The new scenarios roughly double the length of a repetition, so do a first live run of them with `--repetitions 1`.

### How to read the report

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

### Tokens

When `ANTHROPIC_API_KEY` is set, tokens come from Anthropic's token counting endpoint, with the cost of an empty message subtracted. Otherwise the report says so and uses the number of bytes divided by four, which is an estimate.

### Failures and cleanup

A failed read is retried up to twice, after a longer pause. A failed write is never retried, because its outcome is unknown. The scenario is recorded as failed and the run goes on. The run also retries its preflight reads, and it ignores an error raised only while the sessions close after every call has finished.

Every object is named `[PTC-264 test] <run token> ...`. The ids and names are written to the private ledger file (mode 0600, by default in the system temporary directory) as they are created, so you can clean up an interrupted run. The command prints the path of that file to the terminal, and the report never contains it. A new run stops if the ledger file or its `.runs.json` file already exists, because an earlier run may still need them. After each path the harness deletes the tasks and modules it created and confirms each deletion with a read. Plane answers a read of a deleted work item or module with a 403 "permission to view" error or a 404, and only that answer counts as verified. The report counts the verified deletions, the refused deletes and any survivors. If a run is interrupted, `measure --write --cleanup-ledger <file>` deletes whatever the ledger file still lists as pending and prints the same counts. Pages are created private and are never deleted or archived. The report gives their number, and their ids are in the ledger for the owner to remove.

Beside the ledger, every run writes a private `.runs.json` file (the same name with the suffix `.runs.json`) holding every recorded call, before the report is built. The file also holds the run facts: the toolchain version and Git commit, the run date, the tokenade version, the counter, every option that changes a figure and the command line with the placeholder `PROJECT_UUID`. The report prints all of these at its top. If the report step fails, `measure --write --from-runs <file>` rebuilds the report from that file without sending any tool call to Plane, so a long run is never lost. The command still opens its normal hosted session, so the environment must be configured. The rebuild uses the options stored in the file and needs no other option. An option given on the command line overrides the stored value, and the report names both values. `--from-runs` and `--cleanup-ledger` each replace a normal run, and `--from-runs` still needs `--project` and `--write` on the command line.

The report itself prints only fixed scenario names and numbers, never identifiers or names read from Plane. The facade and direct paths run one after another. Both paths are paced the same way. The harness waits `--pause` seconds before every call, and every hosted request, whether it comes from the facade or from a direct call, also passes through the shared local rate budget described in [the rate budget](facade.md#the-rate-budget). The facade makes several hosted requests for one verb, so its latency includes any wait for the budget, and a direct call's latency includes such a wait too.

## Related

- [Benchmarks](benchmarks.md)
- [Benchmark method](benchmark-method.md)
- [CLI reference](cli.md)
