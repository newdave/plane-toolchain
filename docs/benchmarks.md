# Benchmarks

The published benchmark figures are collected here, each with the date, revision and build it came from, and the commands to repeat a run follow at the end. Other documents link here for the figures, and the front page repeats only the headline ones. This chapter does not recompute them, and it does not reconcile two figures for the same thing when they were measured at different times. [Benchmark method](benchmark-method.md) explains how the harness produces the numbers.

## Per-call sizes

The read-only measurement sizes a payload as compact JSON encoded as UTF-8. It counts the bytes of the decoded result. It is neither the size on the wire nor a token count.

### Tool listing
On 19 December 2026, at revision `9f70f00` (release 0.29.0), `plane measure --baseline-only --project PROJECT_UUID --task ABC-12` compared the live `tools/list` result from Plane Cloud with the eight-tool facade listing. The front page [README](../README.md#measured-impact) publishes this comparison.

| Tool listing at release 0.29.0 | Compact JSON bytes |
| --- | ---: |
| Direct Plane Cloud MCP | 77,852 |
| Local facade | 3,735 |
| Reduction | 95.2% |

The earlier measurement below is kept for comparison. On 12 December 2026, at revision `fbe74d1` (release 0.24.0), `plane measure` compared the live `tools/list` result from Plane Cloud with the same listing from the seven-tool facade built locally.

| Tool listing | Compact JSON bytes | Source |
| --- | ---: | --- |
| Direct Plane Cloud MCP | 73,679 | Live listing at `fbe74d1`, 12 December 2026 |
| Local facade at `fbe74d1` | 7,048 | Same measurement, seven-tool facade |
| Local facade with the `help` action (PTC-388) | 3,188 | Measured offline with `measure.facade_listing` and `result_bytes` after PTC-388 |
| Reduction at `fbe74d1` | 90.4% | As published |
| Reduction with the `help` action | 95.7% | As published |

The hosted figure in the `help` row is still the one measured at `fbe74d1`.

Decision [0011](decisions/0011-progressive-disclosure-of-facade-arguments.md) records an earlier size of the facade listing, 5,889 bytes at revision `713f219`, which grew to 7,048 bytes at `fbe74d1`.

The smaller listing costs a turn. An agent that does not yet know an action's arguments makes one `help` call first. On 19 December 2026 the help for one action was between 118 and 613 bytes, and the `help` result for every action of the `task` tool was 6,543 bytes.

### Listing size while verbs were added

Two further measurements were taken while verbs were added. No date or revision was recorded for either, and both used `measure.facade_listing` and `result_bytes`.

| Facade listing | Compact JSON bytes |
| --- | ---: |
| Six tools, before the `intake` tool | 4,614 |
| Seven tools, with the `intake` tool | 5,341 |
| Alternative: the `intake` text added to the `task` description | 5,025 |
| Seven tools, before four verbs were added to `task` | 5,427 |
| Seven tools, with the four verbs in the `task` description | 5,838 |
| Alternative: the four verbs in one new `config` tool | 6,105 |
| Alternative: the four verbs in separate `state` and `label` tools | About 6,441 |

The 5,341-byte and 5,427-byte rows both describe seven tools. They were measured at different points in development and how they relate was not recorded, so they are shown as published. The `intake` tool added 727 bytes: 463 for its description and 264 for the tool entry itself.

### Request example

A fixed example task-create request was 323 bytes sent directly to the hosted server and 236 bytes through the facade, a reduction of 26.9%. The example sized the requests without creating a task. It belongs to the 12 December 2026 listing measurement.

## Workflow results

The write benchmark ran once against Plane Cloud on 12 December 2026 with the six-tool facade. It covered 22 scenarios, including task reads and edits, lifecycle changes, Page edits, module changes and an invalid PQL query. No revision or release was recorded for this run.

| Path | Agent-facing calls | Turns | Estimated request and response tokens |
| --- | ---: | ---: | ---: |
| Local facade | 22 | 22 | 1,992 |
| Direct hosted MCP, expert | 28 | 28 | 37,302 |
| Direct hosted MCP, typical | 65 | 61 | 75,773 |

The README summarises these figures as 95% to 97% fewer estimated request and response tokens.

### The two direct profiles

The expert profile is a direct agent that talks to the hosted Plane MCP server and behaves carefully. It asks for sparse fields where the hosted action accepts them, uses state and label identifiers it resolved in setup and never reads an object again after writing it.

The typical profile is a direct agent that behaves in an ordinary way. It asks for full results, looks up states or labels before every change that needs one, reads a task before changing it and reads the object again after every write.

Both profiles are fixed scripts, so they show what two plausible call patterns cost.

### Individual scenarios

Two single-scenario results were recorded from the same run.

Editing a section of a roughly 6 KB Page used 81 estimated tokens through the facade, 22,741 with the direct expert profile and 34,218 with the direct typical profile.

Adding a task to a module is the case where the direct path was smaller. It cost the direct expert profile 53 estimated tokens and the facade 69.

The harness today creates a large Page of 3,647 bytes of Markdown, which is smaller than the roughly 6 KB Page the published run edited. See [Dataset](benchmark-method.md#dataset). The harness now defines 49 scenarios, where the published run covered 22. A new run therefore gives different figures from the table above and does not repeat it.

### Latency

Individual facade calls in the published run took roughly 2 to 12 seconds. Direct calls generally took 1 to 2 seconds, with occasional rate-budget delays. A facade call can combine several hosted requests, so it can take longer than one direct call.

## Cost of extra turns

Every turn after the first sends the whole conversation to the model again. The harness models this as `max(turns - 1, 0) * --context-tokens`, with a default of 20,000 context tokens. A second figure prices the same turns with prompt caching, using a cache share of 0.9 and a cache price of 0.1. With those defaults one extra turn costs 3,800 full-price tokens. The method chapter derives both in [Extra-turn cost](benchmark-method.md#extra-turn-cost).

These figures are assumptions about an agent's conversation, because the harness never counts a real one. The published table above leaves them out and shows only request and response tokens. Apply the model to its turn counts yourself if you want the figure.

## What the figures do not show

- The write benchmark ran once. Single-run figures carry no spread, and the harness paced its calls.
- The token figures are bytes divided by four, an estimate. They are not counts from a tokenizer.
- The totals exclude setup, tool definitions, skill text and the conversation context that later turns send again. A client that loads only the schemas it uses sees a different effect on its model context.
- A facade call can send several requests to Plane. The calls column counts only requests from the benchmark driver to its endpoint, so it does not count those hosted requests.
- Latency is a median of single calls on Plane Cloud at one moment. Treat it as indicative.
- The listing sizes count decoded results as compact JSON. They exclude transport envelopes.

The full list of assumptions is in [Assumptions and limits](benchmark-method.md#assumptions-and-limits).

## Reproduce a run

Run these commands from a checkout of this repository, with the Plane connection settings in the environment as described in [Configuration](configuration.md). The `plane:measure` task in `mise.toml` runs `uv run --locked python -m plane_toolchain.cli measure`, so everything after `--` goes to `measure`.

The read-only measurement sends no write. It needs an explicit `--project`, because `PLANE_PROJECT` alone is refused, and a `--task` identifier in that project.

```sh
mise run plane:measure -- --project YOUR_PROJECT_UUID --task ABC-12
```

Add `--page YOUR_PAGE_UUID` to include the Page read and Page section update request measurements. Add `--child-page YOUR_CHILD_PAGE_UUID` with `--page` to compare reading a whole Page with reading its child Page. `--baseline-only` skips the whole-project task reads and still needs `--task`. It cannot be combined with `--child-page`.

The write benchmark takes `--write`:

```sh
mise run plane:measure -- --project YOUR_PROJECT_UUID --write --repetitions 1
```

`--repetitions` defaults to 3. Other options are `--pause` (seconds between calls, at least 10, default 12), `--context-tokens`, `--cache-share`, `--cache-price`, `--count-model`, `--launcher` and `--ledger`. The command refuses `--write` combined with `--task`, `--page`, `--child-page` or `--baseline-only`.

**The write benchmark creates tasks, modules and Pages in the project you name. Run it only in a project set aside for benchmarks.**

What it creates, names and removes:

- Every object is named `[PTC-264 test] RUN PROFILE REP KIND`, where `RUN` is a random run token.
- After each path and again at the end, it deletes the tasks and modules it created and reads each one back. A deletion counts as verified only when Plane answers that the object is not found. Objects that survive are counted in the report.
- It never deletes Pages. They are created private and stay in the project. The report gives their number and the ledger lists their identifiers for the owner to remove.
- It writes a private ledger file, `plane-measure-RUN.json` in the system temporary directory unless `--ledger` names another file, and a `.runs.json` file beside it. Both are mode 0600, and both hold identifiers and content from the project.
- If a run stops part way, `--cleanup-ledger LEDGER_FILE` deletes what the ledger still lists as pending.

Before it creates anything, the harness prints an estimate of its running time to standard error. Three repetitions take well over an hour, because every call is paced. To rebuild a report from a saved `.runs.json` file without sending any tool call to Plane, use `--from-runs`. [Rebuilding a report](benchmark-method.md#rebuilding-a-report) gives the command and its limits.

Set `ANTHROPIC_API_KEY` for exact token counts. Without it the report uses bytes divided by four and says so.

## Related

- [Benchmark method](benchmark-method.md)
- [The measure command](measure.md)
- [Facade reference](facade.md)
