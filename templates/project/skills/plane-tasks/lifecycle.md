# Lifecycle
- `task start` only when implementation or verification begins; never for backlog work or every child of an umbrella task.
- `task pause` when work stops and nobody continues it. Record what is done, what remains and the next step.
- Blocked on a human decision: `task block` with the exact question and at least two options. It posts the comment, adds `awaiting-decision` and leaves In Progress unless `keep_active`. When answered, `task unblock` and resume.
- `task finish --done` only when acceptance and the project's merge and deployment gates are met. Otherwise `task finish` without `--done`, and keep the task out of Done.
- Dependencies: `relation add` blocked_by from the dependent task. Description text is not a dependency. `relation plan` adds many blocked_by relations after checking them for cycles, and writes only when `apply` is true.
- To act on a task you read earlier, pass its `updated_at` as `if_unchanged_since`; the lifecycle verb then refuses before any write if someone changed the task.
- Reconcile status at start, pause, handoff and finish, including before the session ends.
