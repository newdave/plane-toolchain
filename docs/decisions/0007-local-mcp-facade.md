# 0007: Local MCP facade, API-key authentication and write verification

- **Status:** Accepted; the facade and project registrations ship in PTC-197. Later work extends it without changing the decision: PTC-199 makes the project installer register the facade, and PTC-198 adds the facade rows to `measure`.
- **Date:** 2026-12-05
- **Follow-up tasks:** PTC-192 (this record); PTC-200 (hosted baseline measure); PTC-193 to
  PTC-196 (verb core); PTC-197 (facade); PTC-198 (facade measure); PTC-199 (skill and installer)
- **Supersedes:** decision 1 of 0006 and its first and third consequences, from the day the
  facade ships. Decisions 2 to 4 of 0006 stand, and decision 5 is superseded in practice by PTC-199, which writes the stdio entry.

## Context

Decision 0006 connects agents straight to the hosted Plane MCP server over OAuth. That works, but
it leaves the cost of each Plane session to the agent's discipline:

- The lean-read measures (PTC-189, PTC-190) are advice in the `plane-tasks` skill. Nothing stops a
  wide read.
- The skill is 19,246 bytes and loads in every session that touches Plane. Its tool catalogue was
  already stale on 2026-12-05.
- `page retrieve` takes no `fields` and returns one body in five encodings. A name-only
  `page update` returned 65,330 characters.
- `page update` and `description_html` replace a whole body, so an agent sends the full body as
  output and reads it before and after.
- The hosted server has 33 tools. Their schemas are an estimated 15,000 to 25,000 tokens for a
  client that loads tools eagerly. Claude Code loads them on demand, so this saving may be near
  zero there. PTC-200 measures it.

A hook guard, the CLI as the only agent surface, and a hosted gateway were considered. The owner
chose a local facade on 2026-12-05.

## Decision

1. Add a verb core, shared by the `plane` CLI and a local stdio MCP facade
   (`python -m plane_toolchain.facade`). The core calls the hosted MCP server through
   `connection.py`. It has no REST client and nothing is deployed. A client with a shell uses
   the CLI verbs; the facade serves clients without one and holds no logic of its own.
2. The facade and the CLI verbs authenticate with `PLANE_API_KEY` from the environment, on the
   API-key endpoint. The facade refuses every call while `PLANE_ENABLED` is not `true`.
3. Agents send Markdown and read Markdown. The core converts Markdown to HTML with
   `markdown-it-py` on writes and HTML to Markdown with `markdownify` on reads. Both are limited
   to one shared subset (headings, lists, code, bold, links, tables), held to it by a round-trip
   test. A write converts only the section the agent sends; every other section keeps its stored
   HTML. Raw HTML inside Markdown is escaped. An element outside the subset is returned as HTML
   on read and refused on write.
4. A hosted create or update response that returns the stored object is the verification of that
   write. No reread follows it. A call that returns nothing (for example `manage_workitems`) or
   that fails is still confirmed by a read. The read immediately before a write stays.
5. Order and gates: PTC-200 measures the hosted baseline first, and the owner reviews it before
   the write verbs and the facade start. PTC-199 installs the facade in consumer projects only
   if PTC-198 shows a saving over the hosted server with the current skill.

## Consequences

- Every agent acts as the key's owner, not as its own Plane account. The workspace has one
  member today; revisit this when it has more.
- `currentUser()` in PQL is unavailable to agents. They use the member UUID.
- Any command an agent runs can read `PLANE_API_KEY` from its environment. The key still never
  goes into arguments, files or logs.
- `PLANE_ENABLED` becomes enforcing for agents that go through the facade, not advisory.
- The facade is not enforcement. A user-level Plane connector outside the project still reaches
  the hosted server directly, and project scope cannot remove it.
- Two new runtime dependency trees (`markdown-it-py`; `markdownify` with `beautifulsoup4`).
  Versions and licences are checked in PTC-193 and PTC-194 before they are added.
- A consumer project must be able to start a Python process from the toolchain checkout. The
  hosted entry needed only a URL.
- PTC-197 switches this repository's `.mcp.json` and `.codex/config.toml` to local stdio.
  Consumers keep their existing registration until PTC-199 passes its measurement gate.
- Existing CLI commands keep their rereads until the verb work changes them. The `plane-tasks`
  skill and the consumer `AGENTS.md` template still tell agents to reread; PTC-199 updates them.
- Plane rewrites HTML on save, and its web editor re-saves a description with its own markup
  when a person opens it. Checks compare parsed elements and text, never bytes.

## Rollback

Remove the facade entry from `.mcp.json` and `.codex/config.toml` and restore the hosted OAuth
entry `https://mcp.plane.so/http/mcp`. For a consumer project, run `revert`, then `apply` from a
toolchain revision before PTC-199. No data in Plane changes shape, so nothing needs migrating
back.
