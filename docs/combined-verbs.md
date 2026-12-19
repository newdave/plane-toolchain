# Combined verbs: fewer calls and turns

Some facade verbs do several hosted steps in one call. Agent authors can use this page to see what each one replaces, in what order its steps run and what the result says when a step fails. The verbs are `task show` with several refs, `task create` with its setup options, `task update` with several changes, `page create` with `task`, the lifecycle verbs `task start`, `unblock` and `finish` with `comment` and `release`, and `relation plan`.

## Why turns cost more than calls

Every turn an agent takes sends the whole conversation to the model again. A tool call that returns its answer costs the call itself, but the extra turn that follows it, to read the answer and decide the next call, costs the conversation so far on top. A task that takes five calls in five turns therefore costs more than one call that does the same work, even when both send the same requests to Plane. The combined verbs exist to cut the number of turns. [Benchmarks](benchmarks.md) gives the measured effect, and [Benchmark method](benchmark-method.md) explains how it was measured.

Two limits apply to every combined verb. One facade call still sends several hosted requests, and each one spends from the local rate budget, so a verb that does six things is six requests. [Request translation and verification](request-translation.md#pacing-and-rate-limits) describes the budget. A call that stops partway can also leave the earlier steps applied, because the facade does not undo them. The sections below say how each verb reports that.

## task show with several refs

`ref` can be a list of up to 10 identifiers or UUIDs. The facade reads them one after another with one hosted `workitem` retrieve each, plus a state, label or member list when a name has to be looked up, so each request passes through the rate budget in turn. An empty list is refused, and so is a list of more than 10 with `task show reads at most 10 tasks in one call`. `fields` and `section` apply to every ref.

The result is `{"tasks": [...]}`, with one entry per ref in the order given. Each entry carries the `ref` as written. A ref that is malformed or cannot be read becomes an entry with `ref` and `error`, and the other refs are still read. A call can therefore succeed with some entries in error, and the agent should look for the `error` key.

## task create with setup options

A plain create sends one request. The setup options are `state` or `start`, `labels`, `assignees`, `parent`, `module` and `dependencies`, and with them the same call also does the work an agent would otherwise do in later turns. You cannot combine `state` and `start`, because `start` sets In Progress. The label `awaiting-decision` is refused here, because it belongs to `task block` and `task unblock`.

Before the create, the facade checks everything it can. It validates the body and its layout, resolves the parent chain and each dependency identifier, retrieves the module, and resolves the state, labels and assignees to UUIDs. A bad name stops the call with nothing created.

The facade then creates the task and verifies the create from its response. The follow-up steps run once each, in this order: the parent check, adding the task to the module, the dependencies, the state, the labels, the assignees and the start. A step runs only if you asked for it. When the call set a state, labels, assignees or `start`, one read of the new task at the end checks the stored state, labels, assignees and start date.

If any step fails, the task already exists. The call fails with an error that names the task and the step:

```text
Task created with id <uuid>; verification or follow-up failed. Outcome unknown for state. Not attempted: labels, assignees. Inspect it before retrying
```

The step names are `parent`, `module`, `dependencies`, `state`, `labels`, `assignees`, `start` and `readback`. A step is reported as an unknown outcome even when Plane refused it, and no step is repeated. The agent should read the task, apply what is missing and not create it again. When the create's own response does not match what was sent, the error gives the id and no step detail. The CLI exits with status 5 for these errors.

## task update with several changes

`task update` takes fields (`name`, `state`, `priority`), `add_label`, `remove_label`, `assign`, `unassign` and a parent change (`parent` or `clear_parent`) in one call. A change to only plain fields, to only labels, or a single change of any other kind uses the shorter path it always had. Anything beyond that takes the combined path. A label, assignee or parent change cannot be combined with a body or `section` change, and a section change cannot change fields.

The combined path resolves every name first, so an unknown one changes nothing. It reads the task's current values once and skips a change that is already in place. Then the writes run in a fixed order: one `update` for the fields and the parent, one `manage_label` for the label changes, one `manage_assignee` to assign and one to unassign. One final read checks every changed field, unless the only write was the field update and its response already holds every value.

A state or parent change is settled by reading it back when it fails with an uncertain outcome, as [Request translation and verification](request-translation.md#uncertain-writes) describes. A write is never repeated otherwise. When a step fails the error lists what happened to each change by option name:

```text
Task update incomplete: applied state; add_label refused, not applied; not attempted assign. Inspect the task before retrying
```

The parts are `applied`, then the failed change as `refused, not applied` for a definite refusal or `outcome unknown` otherwise, which includes a rate limit that the facade could not settle, then `not attempted`. If the final read fails the message says `the readback failed, so nothing is confirmed`, and if a field does not match it says `not confirmed by readback` with the field names. Earlier steps stay applied.

## page create with task

`page create` takes an optional `task` that attaches the new Page to a task. The task is resolved first, so an unknown task creates nothing and a task in another project is refused. The Page is then created and verified, and the facade attaches it: it reads the task's attached Pages, attaches the Page and reads the list again to confirm.

If the attachment fails, the Page stays and the call still returns it, with `attached` false, an `attachment_error` and a `note` that tells the agent to run `page link` to retry. On success the result adds `attached` true and the task id. An agent should check `attached` before it assumes the link exists.

## Lifecycle verbs with comment and release

`task start`, `unblock` and `finish` take an optional `comment`, a Markdown note posted as evidence. `pause` and `block` post their own comment, built from `done`, `remaining` and `next_step` or from `question` and `options`, and they take no `comment`. All five take `if_unchanged_since`, which refuses the call when the task's `updated_at` differs.

`start`, `unblock` and `finish` share one order. The facade converts the comment to HTML first, so a bad comment fails before anything is written. It reads the task and, where needed, the state or label lists, writes the state, date or label change and verifies it, and posts the comment last.

`pause` and `block` post their comment before they change the task, so the reason is stored before the task leaves In Progress. If the later state or label change fails, the call fails and the comment stays. Read the task, then run the same verb again. The repeat reuses the stored comment when the task has not changed since the first attempt, and posts it again when it has.

For `start`, `unblock` and `finish`, a failed comment is the one failure that does not fail the call, because the change is already stored. The result then carries `comment_posted` false and `comment_error`, and the agent must not repeat the change. A comment carries an `external_id` made from the task, the verb, the text and the task's `updated_at`, and the facade looks for it first, so a retry does not post the same comment twice. When the task already matched, the outcome is `unchanged` and no state is written.

`task finish` also takes `release`, the identifier of the task for the next release, and `release` needs `done` set to true. The order is:

1. Read the finished task.
2. Link the release task. The facade reads the release task, refuses one that is the task itself, in another project or in a completed or cancelled state, reads its relations, checks that the new link makes no cycle and adds `blocked_by` from the release task to the finished task. A link that exists is left alone. The release task's state and dates are never changed.
3. Write `target_date` and, with `done`, the Done state.
4. Post the comment.

The link goes first. A task therefore never reaches Done without its release link, and a rerun after a failed state write finds the link in place. If the link fails, nothing about the task has changed. If the state write fails after the link, the link stays and the error is the state write's. The result of a finish reports `target_date`, the `previous_target_date` when there was one, and `release` with the two identifiers.

## relation plan

`relation plan` takes `pairs`, a list of objects with `blocked` and `blocker` identifiers, and `apply`. One call replaces reading every task's relations, checking for cycles by hand and adding the missing links one at a time.

Without `apply` the call changes nothing. The facade validates the pairs offline, dropping duplicates and refusing an identifier that is malformed, a task that blocks itself and any cycle. It then retrieves each task by identifier, requires all of them to be in the one project, and walks the existing relations of the tasks and of what they connect to, at most 500 tasks, to check the combined graph for cycles. It reports `applied`, `pairs`, `missing` and `links`, the list of links that do not exist yet.

With `apply` set to true it then adds the missing links, one `create` per blocked task followed by a read of that task's relations, with a pause of half a second between tasks. It never deletes a relation. The result adds `added`, the number of links written.

If a write or its read-back fails, the call fails with that error. Links already written stay. The names of the links written and of the task that failed go to the facade's standard error, not to the agent. A rerun is the safe way to continue, because it plans only the links still missing. A plan of many pairs spends a request for each task it reads, so run it without `apply` first and check the `missing` count against the rate budget.

## Related

- [Request translation and verification](request-translation.md)
- [Tool coverage](tool-coverage.md)
- [Facade reference](facade.md)
- [Benchmarks](benchmarks.md)
