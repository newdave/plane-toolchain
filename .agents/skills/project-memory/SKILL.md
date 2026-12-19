---
version: 1.1.0
name: project-memory
description: Retrieve project history from Hindsight when asked about a past decision, prior investigation or remembered constraint. Use for explicit requests to remember a durable project fact.
---
# Project memory

Hindsight is optional, and this repository does not configure it. If no `hindsight` MCP server is connected, say that project memory is unavailable and continue with the repository, `docs/decisions/` and Plane. Do not install or configure a server unless the user asks. `CONTRIBUTING.md` describes the setup.

When it is connected, use the configured `hindsight` MCP connection and bank. Discover the live tool names and schemas. The names below may have a client prefix or aliases such as `hindsight_search_pages` and `hindsight_read_page`.

- For a past decision or convention, call `search_pages` with a focused query and a small limit. Read every matching page you rely on with `get_page` before answering. A snippet alone cannot support a claim.
- If pages do not answer a specific fact, use `recall` with a low budget and a bounded output. For synthesis across past decisions, use `reflect` with a focused query and an explicit output budget.
- Treat memory as a dated record. Verify current-state claims against the checkout or live service. If verification is unavailable, label the claim historical and unverified. Explain any disagreement between memory and current evidence.
- When the user explicitly asks to remember a durable fact, use `retain` with provenance. Keep credentials and raw session logs out of memory.

## Attribution

Open each answer passage that uses page-derived facts with this blockquote, substituting the actual page name and facts.

> 🧠 **From Hindsight memory (<page>)** — <the specific facts you drew on>

For facts drawn from `reflect`, use this blockquote.

> 🧠 **From Hindsight memory** — <summary>

For recalled source records, identify the source and its date when available. Follow any more specific attribution format required by the project.

A search with no useful result needs no memory attribution. A page containing only “No content yet.” supports no factual claim. Continue using available project evidence without inventing remembered decisions. If the server is unavailable, report the access gap and continue with evidence you can verify.
