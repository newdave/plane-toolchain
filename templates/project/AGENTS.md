<!-- plane-toolchain:begin (managed by scripts/install_project.py; edit outside this block) -->
## Task management: Plane

Plane is the authoritative system for this project's scope, acceptance criteria, dependencies and status.

- Use the `plane` MCP server for every task read and write. A write response that returns the stored object verifies the write; confirm a write that returns nothing or fails with a read before any retry.
- Do not keep a parallel backlog in repository files, TODO comments or agent todo lists.
- Treat "tasks" or "the queue" as this project's Plane work items.
- Set a priority (`urgent`, `high`, `medium` or `low`) on every work item you create, never `none`.
- Move a work item to In Progress only while it is actively worked on.
- Move it to Done once its acceptance criteria are met and its change is merged. Releasing or deploying is separate work: ship it, or link the open release task with `task finish --done --release`. Never keep merged work In Progress to wait for a release.
- Store specs, plans and other planning narratives as project Pages, not repository files.
- When blocked on a human decision, post a comment with the exact question and options, add the `awaiting-decision` label, and move the task out of In Progress unless other work on it continues; the verbs verify both writes. Remove the label when answered and resume.
- Keep Plane endpoints, project IDs and credentials out of committed files. Non-secret values go in ignored `config/local.env`. The API key comes from the environment or SOPS-encrypted `config/plane.enc.env`.
- Check the local switch with `.plane/plane.sh status`. Change it with `.plane/plane.sh enable` or `disable`.
<!-- plane-toolchain:end -->
