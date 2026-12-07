---
name: process-backlog
description: Use when asked to process backlog, work the queue, or proceed with selected tasks. Processes the requested Plane queue until no eligible work remains in the run.
version: 1.1.0
---
# Process backlog

Use `plane-tasks` for Plane identity, lifecycle, dependencies and verified writes. Apply the
user's requested queue and delivery boundary. A backlog request authorises processing tasks
within that scope. Follow repository policy for shipping and merge authority.

## Select work

- Default queue is this project's Backlog or Todo, highest priority first, then oldest.
- A supplied task list, prefix, module, label or cycle narrows the queue. Use server filtering
  only where the live tool schema supports it.
- Skip open prerequisites, `awaiting-decision` items and work active in another session.
- Keep a run-local set of deferred task IDs, reasons and observable unblock conditions in the
  agent's execution context. Exclude these IDs from subsequent selection even when their
  Plane state is Backlog. Plane remains the authoritative task record.

## Process each eligible item

1. Read the task, acceptance criteria, comments and relations. Confirm that the same work is
   not already delivered or active elsewhere. Move it to In Progress and reread the update.
2. Use an isolated worktree when code changes need isolation. Delegate bounded work when
   authorised by the user or applicable project instructions. Give each worker the task's
   scope, acceptance criteria, delivery boundary and repository check commands.
3. Discover checks from repository instructions, task criteria, package scripts and CI.
   Run the required checks using pinned tools. Use `scripts/check.py` and
   `scripts/run_tests.py` when this repository defines them. Record exact commands and results
   in the task comment and verify the comment.
4. Use `ship-branch` up to the authorised stage. A PR-only run ends delivery at an open PR.
   Human-only merge policy also keeps the work awaiting a human merge. Record the PR and
   remaining gate, move the task out of In Progress when active work stops, and defer its ID.
5. Mark Done only when `plane-tasks`, project policy and every acceptance criterion permit it.
   Reread the state change. Select the next eligible, non-deferred item.

## Defer and continue

- For a human decision, post the exact question and options, add `awaiting-decision`, and move
  the task out of In Progress unless other work continues. Verify the writes. Record the
  decision as its unblock condition and continue with another task.
- For missing access, an external outage or a failed gate that cannot be fixed in scope,
  record evidence, completed work and the remaining requirement. Return the item to Backlog
  or the project's waiting state, verify the write, and defer its ID for this run.
- For a recoverable in-scope failure, make a bounded repair and test it. Repeated failure
  without new evidence requires deferral rather than immediate reselection.
- Resume a deferred item only after observing its recorded unblock condition, such as a new
  answer, restored access, a completed prerequisite or a confirmed merge. A later loop
  iteration or an unchanged task state supplies no new evidence. Honour any user retry limit.
- Record discovered scope in the project's intake destination after checking duplicates.

## Finish

Stop when every item in the requested queue is completed, deferred or ineligible. Report each
completed task with its evidence and PR, and each remaining task with its state, reason and
unblock condition. Keep status accurate when the user asks for progress, then continue active
work within the same scope. Persist handoff details in Plane rather than a repository backlog.
