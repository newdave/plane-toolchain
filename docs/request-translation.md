# Request translation and verification

The facade rewrites every call before it reaches Plane and every answer before it reaches the agent. Agent authors can use this page to see how: name resolution, the Markdown and HTML boundary, sparse reads, paged results, write verification, the conflict check before an edit and request pacing. It ends with one worked example of a single `task update`.

An agent sends short arguments such as a task identifier, a state name and Markdown. The facade turns them into hosted requests, checks what Plane stored and returns a small Markdown result. [Tool coverage](tool-coverage.md) lists the hosted actions behind each verb, and [Combined verbs](combined-verbs.md) covers the verbs that send several requests in one call.

## Names and identifiers

A verb takes a task as `ABC-12` or as a UUID. An identifier is a project prefix, a hyphen and a number, and the facade upper-cases it. It resolves the identifier with the hosted `workitem` action `retrieve_by_identifier`, which returns the task's UUID and the UUID of its project. A UUID is used as given, in lower case with hyphens. A value that is neither is refused before any request with `Task must be a UUID or an identifier such as PTC-12`. When a call names `project` and the identifier belongs to a different project, the facade refuses with `Task is not in the --project given` instead of choosing one. `ids.py` holds the identifier pattern and the UUID helpers.

States, labels and members are resolved by `names.py`. The facade loads a project's list of states, labels or members once per session and keeps it. A call that is about to write asks for a fresh copy, so it never acts on a stale name.

| Value | How it is resolved |
| --- | --- |
| A state | A UUID that belongs to the project, or a name compared without regard to case. A name shared by two states is refused, and the message lists each candidate with its group and id. An unknown name lists the project's states. |
| A label | The exact name or, for `label_show`, a UUID. A missing name is refused. |
| A member | `me`, an email address or a display name. The message for an unknown or ambiguous member names display names only, never an email address. |
| A lifecycle state | `task start`, `finish`, `pause` and `block` look for a state by name inside a state group: `In Progress` in `started`, `Done` in `completed` and `Backlog` in `backlog`. |

A lookup that misses the cached list loads the list once more before it gives up. Resolution runs before the first write, so an unknown name changes nothing in Plane.

## Hosted arguments

The facade builds the hosted arguments from the verb's own. It adds the project id, since a verb works in the configured project unless `project` names another, and it replaces names with UUIDs. It converts `markdown` and `body` to the hosted `description_html` or `comment_html`, and it turns `section` into a local operation on a body it has already read. A verb that sends several hosted requests builds each one from the answer to the one before.

## Markdown and HTML

An agent sends and receives Markdown, and `markdown.py` is the only place where Markdown and HTML meet.

On a write, Markdown becomes HTML with CommonMark plus tables and links written as `https://` addresses. Raw HTML in the text is escaped, and the `raw` tool and `comment update` also refuse text that contains a known HTML tag with `A *_html argument must be Markdown, not HTML; the facade converts it for Plane`. The converter refuses Markdown that produces an element Plane's editor does not carry, such as a block quote or an image, with `Unsupported Markdown construct: blockquote`. The facade also removes whitespace between blocks, because Plane's editor turns each such text node into an empty paragraph or an empty bullet.

A task body also has to follow the project's layout. The `##` headings `Context`, `Scope` and `Acceptance` are required, and `Files`, `Preconditions`, `Dependencies` and `Notes` are optional. They must appear in that order, and `Scope` and `Acceptance` must hold a list. The facade refuses a body that breaks the layout and lists the problems.

On a read, HTML becomes Markdown under the base name of the field: `description_html` becomes `description` and `comment_html` becomes `comment`. The hosted `*_stripped`, `*_binary` and `*_json` copies of a body are dropped. HTML that Markdown cannot represent stays as HTML, and a notice at the end of the text names the elements, for example `[HTML preserved for unsupported elements: iframe]`. Empty list items that Plane's editor left behind are hidden, and a notice says how many and points to `task repair`, which removes them.

## Sparse fields and lean rows

A read asks Plane only for the fields it needs. `task show` requests `id,name,state,priority` unless `fields` says otherwise, and `task list` requests `name,state,priority`. The word `description` in `fields` stands for the hosted `description_html`. When the fields include a state, labels or assignees, the facade asks Plane to expand them, so a row carries names and no UUIDs. A list or a string of comma-separated names is accepted.

The facade trims what it gets back. A member row keeps an id, a name and a role, and never an email address. A comment row keeps its id, Markdown text, creation time and the author's display name. A `task search` result keeps an id, an identifier and a name, and leaves out rows from other projects.

`task show` with `section` reads only the description and extracts one section on the facade's side. The heading must match exactly one heading in the body, compared without regard to case, and the section runs to the next heading of the same or a higher level. `section` cannot be combined with `fields`. `page show` takes `section` in the same way. The agent receives one section, but the hosted read still returns the whole body to the facade.

## Paged results

A list returns one page by default. The result holds `results`, `total_count` and, only when more rows exist, `next_cursor`. Pass that value as `cursor` to read the next page. Plane keeps `next_cursor` set on the last page, so the facade offers it only when the hosted reply says another page exists. `per_page` is at most 100.

Pass `complete` as `true` to read every page. The result is then a plain list of rows, with no `results` or `total_count`, and `complete` cannot be combined with `cursor`. The facade follows hosted cursors for at most 100 pages and fails on a repeated or missing cursor. Every page is a hosted request that spends from the rate budget.

## Hosted response shapes

The hosted Plane server answers a list with a `data` array and a `pagination` object, and it names some work item fields differently from the facade. The facade translates both at its single connection to the server, so every verb, the CLI and the `raw` tool see the same shapes whichever form the server uses. The older `results` envelope is still accepted unchanged.

- A page whose `next` holds a number is offset paged. The facade turns that number into a `next_cursor` of the form `offset:N`, and a `cursor` of that form is sent back to the server as its `offset`. Treat the cursor as opaque and pass it back unchanged.
- A page that carries `has_more` and `next_cursor` is cursor paged, and its cursor is passed through as it is.
- An empty `cursor` is left out of the request, because the first page needs none and some hosted lists, such as the project's states, accept no cursor at all.
- A field you request as `state`, `labels`, `assignees` or `project` is sent to the server as `state_id`, `label_ids`, `assignee_ids` or `project_id`. Names that the facade expands, such as the state name, still arrive as before. A work item row that carries `project_id`, `state_id`, `label_ids` or `assignee_ids` also gets `project`, `state`, `labels` or `assignees` with the same value, unless the row already holds that key, as it does for an expanded state.

Write requests are not changed, because the server still takes `state`, `labels` and `assignees` when you write.

## Write verification

The facade checks every write, so an agent does not read a task, Page or comment back afterwards. Decision [0007](decisions/0007-local-mcp-facade.md) sets the rule. When the hosted response returns the stored object and the object holds every value that was sent, that response is the proof and no read follows. When the response is empty, omits a sent field or holds null for it, one read limited to the sent fields decides. A stored value that differs from the one sent is a read-back error. The agent sees `write not confirmed by readback; check the remote state`, and the CLI exits with status 5. The facade compares text and HTML as parsed elements and text, so the markup Plane's editor adds does not count as a difference. [The facade reference](facade.md#write-verification) lists the check for every verb, and `raw_readback.py` applies the same rule to `create` and `update` calls made through `raw`.

Some writes cannot be proved by their response. `manage_label`, `manage_assignee` and `manage_workitems` return nothing, so the facade always reads the result after them.

### Uncertain writes

After a rate limit, a server error or a transport failure such as a timeout, the facade cannot tell whether Plane stored the change. Decision [0009](decisions/0009-settle-uncertain-writes-by-reading-back.md) lets the facade settle the outcome for four kinds of write only: a state change, a label add or remove, an assignee add or remove and a parent set or clear. The facade already holds the old value, so after an uncertain failure it reads the field through the same connection. If the new value is stored, the write succeeded and nothing is sent again. If the old value is stored, the write is sent once more. If the read fails or shows neither value, the original error is returned. A definite refusal, which is an HTTP 4xx answer other than 408, 425 and 429, proves nothing changed and is not settled. A rate limit that asks for a wait of more than 60 seconds is returned at once instead of being waited for.

The facade never repeats any other write after an uncertain failure, which covers creates, comments, bodies, sections, names and priorities. The agent gets an error such as `Plane MCP request failed; remote outcome must be checked`, followed by the cause, and must read before it tries again. A failed Page patch also returns the Markdown the agent sent, as `Pending Markdown`, so the agent can retry without writing it out again.

## Conflict check before an edit

Plane's update actions take no version precondition. Before it replaces a task section or patches a Page, the facade reads the body again and compares it with the copy it edited. A task body must match exactly. A Page must match in body and in `updated_at`. A mismatch stops the write with `Task description changed since it was read; read it again and repeat the edit`, or with the Page equivalent, and the CLI exits with status 6. The check narrows the window in which an edit from another client can be overwritten, but it cannot close it, because that client can still write between the second read and the update.

The lifecycle verbs take an `if_unchanged_since` argument for the same purpose. It holds the `updated_at` value the agent saw, and a task that has changed since then is refused.

## Pacing and rate limits

Plane Cloud allows 60 requests a minute for each API key. `rate_budget.py` counts every hosted request, including the two that open a session, in a sliding window of one minute and waits before a request that would exceed the budget. The default budget is 45 requests, which leaves room for other clients on the same key. `PLANE_RATE_BUDGET` sets a whole number from 1 to 60, and any other value keeps the default. The count is kept in a small file under `XDG_CACHE_HOME` or `~/.cache/plane-toolchain`, named by a hash of the workspace, so every process on the machine shares it. The counter cannot see requests from other machines. [Configuration](configuration.md) lists the variable.

The facade also starts hosted tools at least one second apart. Pacing and the budget delay a call and never refuse it.

When Plane answers HTTP 429 anyway, the facade raises `Plane rate limit exceeded (HTTP 429)` with the `Retry-After` wait when Plane gave one, capped at an hour. It then tells every local process to wait until that time has passed. It does not retry the call itself. The agent can repeat a read, but must check a write first.

There are two exceptions. A write to a state, label, assignee or parent that fails with a rate limit asking for a wait of 60 seconds or less counts as an uncertain outcome. The facade reads the field back and sends the write once more only if the change is missing. A bulk `task repair` waits for the `Retry-After` time, or 15 seconds multiplied by the attempt number when Plane gave none, and repeats rate-limited calls up to six times, because Plane refuses them before acting.

A facade result that waited or that left fewer than 10 requests in the budget carries a `rate` note with `used`, `budget` and `waited` in seconds. See [the rate budget](facade.md#the-rate-budget).

## A worked example

An agent calls `task update` with `ref` set to `ABC-12`, `state` set to `In Review` and `add_label` set to `docs`. The call changes a field and a label, so the facade takes the combined path.

1. It checks the arguments, then resolves `ABC-12` with `workitem` `retrieve_by_identifier`. The reply gives the task and project UUIDs.
2. It lists the project's states with `state` `list` and picks the one named `In Review`. It lists labels with `label` `list` and picks `docs`. A name that does not exist stops the call here, with nothing written.
3. It reads the task's current `state` and `labels` with `workitem` `retrieve`, limited to those fields. If the task already has both values, it writes nothing.
4. It sends `workitem` `update` with the state UUID. A state change is a settled write, so an uncertain failure is resolved by a read.
5. It sends `workitem` `manage_label` with `add_label_id`. The reply is empty, so this change is read back.
6. It reads `id`, `state` and `labels` once with `workitem` `retrieve` and compares each with what it wanted.
7. It returns the task id with the stored state and labels.

One agent call sends seven hosted requests, plus two more the first time a session connects. If step 5 is refused, the agent gets `Task update incomplete: applied state; add_label refused, not applied. Inspect the task before retrying`, and the state change stays in place.

## Related

- [Tool coverage](tool-coverage.md)
- [Combined verbs](combined-verbs.md)
- [Facade reference](facade.md)
- [Safety model](safety-model.md)
