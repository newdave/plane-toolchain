<!-- plane-toolchain:begin (managed by scripts/install_project.py; edit outside this block) -->
## Task management: Plane

Plane is the authoritative system for this project's scope, acceptance criteria, dependencies and status.

- Use the `plane` MCP server for every task read and write. A write response that returns the stored object verifies the write; confirm a write that returns nothing or fails with a read before any retry.
- Send independent `plane` calls together in one turn, because each extra turn re-sends the whole conversation. Do not read a task back after a create, update or lifecycle call: its result shows the stored values and is the verification. Use one combined call where one is enough: `task create` with `state`, `labels`, `assignees` or `start`; one `task update` for every field, label, assignee and parent change; `page create` with `task`; `task show` with a list of up to 10 refs; and `task finish` with `release` and `comment`.
- Do not keep a parallel backlog in repository files, TODO comments or agent todo lists.
- Treat "tasks" or "the queue" as this project's Plane work items.
- Set a priority (`urgent`, `high`, `medium` or `low`) on every work item you create, never `none`.
- Move a work item to In Progress only while it is actively worked on. In Progress never marks related work or process that still has to happen, such as a pull request, a check or a merge.
- Move it to Done as soon as its acceptance criteria are met and its code change is committed. Do not wait for the merge. Releasing or deploying is separate work: ship it, or link the open release task with `task finish --done --release`. Never keep committed work In Progress to wait for a release.
- Store specs, plans and other planning narratives as project Pages, not repository files.
- When blocked on a human decision, post a comment with the exact question and options, add the `awaiting-decision` label, and move the task out of In Progress unless other work on it continues; the verbs verify both writes. Remove the label when answered and resume.
- Keep Plane endpoints, project IDs and credentials out of committed files. Non-secret values go in ignored `config/local.env`. The API key comes from the environment or SOPS-encrypted `config/plane.enc.env`.
- Check the local switch with `.plane/plane.sh status`. Change it with `.plane/plane.sh enable` or `disable`.
<!-- plane-toolchain:end -->
