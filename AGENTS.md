# Plane Toolchain

Use `mise run check` before committing. Work on a branch; review the full staged diff and preserve hooks and user changes.

Keep all agent configuration project-scoped. Never modify user-level settings. Never print, write or commit plaintext secrets. Credentials are environment-only. Do not deploy or change live hosts without explicit authority.

Plane owns approved scope, acceptance and status. Use the configured MCP server for task interactions, verify writes by rereading, and keep In Progress limited to active work. When blocked on a human decision, post a comment with the exact question and options, add the `awaiting-decision` label, and move the task out of In Progress unless other work on it continues; reread both writes to verify. Remove the label when answered and resume. Store planning narratives in project Pages. Set a priority (`urgent`, `high`, `medium` or `low`) on every task you create, never `none`. Write task descriptions with real headings and lists (Context, Scope, Acceptance, plus optional Files, Dependencies and Notes), never paragraphs with line-break dashes; the project Page "Task description layout" defines the layout. Keep private project identities and endpoints out of public files.

Plane runs on Plane Cloud through the hosted MCP server, which serves the official tools only; `docs/decisions/0005-plane-cloud-cutover.md` records the switch. Existing Pages may be edited only through the official `page` update (whole body; retrieve immediately before and reread after). Do not archive or delete Pages, and do not delete relations, unless the owner asks for that exact change. Do not silently add other edit paths or deletion during a refactor.

The CE extension code (`ce_tools.py`, the Pages backend and their owner deploy tasks) serves only the legacy self-hosted instance until PTC-188 decommissions it: preserve its permissions and do not extend it. Legacy host names are no longer read; `src/plane_toolchain/legacy.py` keeps only the names the deploy helpers refuse, and changes go through `docs/decisions/0001-neutral-names.md`.

Run examples only with explicit project/task identities. Workflow completion requires a successful deployment and health check. PR merge alone does not mean Done. Never pass secrets to code from fork PRs.
