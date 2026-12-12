# Lifecycle
- `task start` only when implementation or verification begins; never for backlog work or every child of an umbrella task.
- `task pause` when work stops and nobody continues it. Record what is done, what remains and the next step.
- Blocked on a human decision: `task block` with the exact question and at least two options. It posts the comment, adds `awaiting-decision` and leaves In Progress unless `keep_active`. When answered, `task unblock` and resume.
- `task finish --done` once acceptance is met and the change is merged. A merge alone does not prove acceptance.
- Releasing or deploying the change is separate work. Ship it yourself, or pass `release` with the open task that owns the next release or deployment; create that task if none exists. `release` links that task as blocked by the finished one and never starts it. Never keep merged work In Progress to wait for a release.
- Dependencies: `relation add` blocked_by from the dependent task. Description text is not a dependency. `relation plan` adds many blocked_by relations after checking them for cycles, and writes only when `apply` is true.
- To act on a task you read earlier, pass its `updated_at` as `if_unchanged_since`; the lifecycle verb then refuses before any write if someone changed the task.
- A lifecycle result shows the stored fields it confirmed, such as `state`, `start_date`, `target_date` and `awaiting_decision`, with `outcome` set to `unchanged` when nothing needed writing. Do not read the task again after a lifecycle verb.
- Reconcile status at start, pause, handoff and finish, including before the session ends.
