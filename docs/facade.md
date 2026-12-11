# Local Plane facade

This project's client registrations run `templates/project/plane.sh mcp` through mise. The launcher finds `PLANE_API_KEY` in the environment or decrypts it with sops, and then starts `python -m plane_toolchain.facade` with uv. The six stdio tools share the existing CLI implementations. Task descriptions, Page bodies and comments use the shared Markdown converter. Metadata remains structured JSON.

| Tool | Actions |
| --- | --- |
| `task` | `show`, `list`, `count`, `create`, `update`, `repair`, `start`, `pause`, `block`, `unblock`, `finish` |
| `page` | `list`, `show`, `create`, `patch`, `link` |
| `comment` | `list`, `add` |
| `relation` | `list`, `add`, `plan` |
| `module` | `list`, `show`, `create`, `update`, `add`, `remove` |
| `raw` | One supported hosted action |

`task` `repair` takes either `ref`, which repairs one task, or `all` (the project) or `every_project` (the workspace) set to `true`. The bulk forms only report the affected tasks unless `apply` is also `true`. The [CLI documentation](cli.md) describes what repair changes and how it reports.

Each verb takes `action` and an `arguments` object. The descriptions returned by `tools/list` name each action's arguments. An optional `project` UUID selects an explicit project, otherwise the configured project is used. References accept task UUIDs or identifiers such as `ABC-12`. Lists retain pagination unless `complete` is explicitly `true`.

This `task` call reads one task's name and priority. It changes nothing, so it is a safe way to check a new client connection.

```json
{
  "action": "show",
  "arguments": {
    "ref": "ABC-12",
    "fields": "name,priority"
  }
}
```

This `task` call replaces the Acceptance section.

```json
{
  "action": "update",
  "arguments": {
    "ref": "ABC-12",
    "section": "Acceptance",
    "markdown": "- The check passes"
  }
}
```

`task create` needs `name`, `priority` and `markdown`. `task update` accepts `name`, `state` and `priority` together, or one Markdown section replacement. Its result contains verified task metadata. `page create` takes `name` and Markdown `body`, with optional `parent_id` and `access` (`0` or `1`). `page patch` takes `page_id`, `markdown`, and one of `section` or `append_section`. `page patch` and a `task update` section replacement reread the body just before writing and refuse with a conflict error when another client changed it, so a concurrent edit is never overwritten. `comment add` takes `ref` and Markdown `body`, and returns only the new comment's `id` and `created_at` after checking the stored body. `page list` returns lean rows without null fields, and `relation add` returns the task, relation type and related task IDs. The facade sends every result as compact JSON without indentation, which saves tokens; `raw` returns the hosted object, with two exceptions that the `full` option turns off.

`module list` and `module show` (which takes `module_id`) return each module's `id`, `name`, `description`, `status`, `start_date`, `target_date` and `lead`. `module create` needs `name`, and `module update` needs `module_id` and at least one field to change. Both accept `description` as plain text, `status` (one of `backlog`, `planned`, `in-progress`, `paused`, `completed` or `cancelled`), `start_date` and `target_date` as `YYYY-MM-DD`, `lead` as a member UUID and `members` as a list of member UUIDs. An update changes only the fields it names. Both check the module the server returns against the values they sent. `module add` and `module remove` take `module_id` and a non-empty `tasks` list of task references in the module's project. They read the module's work items first, send one write for the tasks whose membership must change, and read the work items again to confirm the change. Archiving or deleting a module has no verb and stays with `raw`, which refuses it unless `destructive` is `true`.

Lifecycle verbs accept `if_unchanged_since` to detect a changed task snapshot. `pause` needs `done`, `remaining` and `next_step` strings. `block` needs a `question` and an `options` list. `keep_active`, `finish`'s `done`, and relation plan `apply` take JSON booleans. The core validates JSON types before a write.

`raw` takes separate `tool`, `action` and `arguments` values. For a hosted tool without an action parameter, use `action` equal to `read`. The hosted schema determines available tools, actions and argument types. Updates covered by a verb return the corresponding verb name. Raw-only task, Page or module metadata updates and archived module lists remain available, and a mixture of covered and raw-only changes requires separate calls. Sparse fields are required for supported work-item reads and module/cycle `list_workitems`. Page and project reads use their own action contracts. Like the verbs, `raw` works in the configured project: a `project_id` in `arguments` that names a different project is refused before any hosted call, unless the separate `project` value names that same project. `raw` refuses a call unless `destructive` is `true` when it would remove, hide, detach or replace stored data. That covers hosted actions and tools whose names contain `archive`, `unarchive`, `delete`, `remove`, `destroy`, `detach` or `unlink`. It also covers any argument whose name contains one of those words or `unassign`, `unsubscribe` or `clear` with a non-empty value, such as `remove_ids`, `remove_user_id`, `remove_label_id`, `detach_ids` or `unlink_ids`, and the `archive` and `archive_pages` arguments with any value. Finally, an `update` or `set` action is refused when it carries a list value, or one of the fields `labels`, `assignees`, `members`, `project_ids`, `link_ids`, `widget_ids` or `row_ids`, because the hosted service replaces the whole stored set with what is sent. Use the additive actions such as `manage_label` with `add_label_id` instead. The refusal names the action or argument. Agents pass `destructive` only when the owner asked for that exact change. The two trimmed `raw` results are the following. A Page `create` or `update` returns the Page's `id`, `name`, `access` and `updated_at`, plus `body_length` (the length of the stored `description_html`) and `body_sha256` (the first 16 hexadecimal characters of its SHA-256 digest) as a short check that the body was stored, instead of the body in five encodings, which is about 4,700 characters for a small Page. A hosted result that carries a `pql_reference`, which is how a rejected PQL query answers, comes back with its `error` and `failed_pql` values and a `hint` that names the hosted `get_pql_reference` tool, without the reference itself. Pass `full` as `true` on the `raw` tool to receive the unchanged hosted result in either case. `relation list` returns related tasks grouped by relation type with `id`, `identifier` and `name`, without empty groups. `task list` and `task count` apply the same PQL error trimming, and `module` results omit fields that have no value.

### Markdown at the boundary

The facade never shows an agent HTML. The hosted Plane server stores and returns every body as HTML, so the facade converts at its edge in both directions, and the rule includes `raw`. Bodies are Markdown both ways.

For a request, `raw` treats every argument whose name ends in `_html`, at any depth, as Markdown. It converts the value to compact HTML with the same converter that the task, Page and comment verbs use, and it sends the result. A value that already looks like HTML, meaning it contains a tag such as `<p>`, `<div>` or `<br>` outside a code span or code fence, is refused with the fixed message `A *_html argument must be Markdown, not HTML; the facade converts it for Plane`, before any hosted write, so nothing is converted twice. Markdown constructs outside the shared subset are refused as they are for the verbs. Updates and creations that a verb covers are still refused in favour of the verb, so the `*_html` conversion matters for hosted tools without a verb, such as Intake.

For a result, `raw` recursively replaces every `*_html` field with a Markdown field of the same base name, so `description_html` becomes `description` and `comment_html` becomes `comment`. A hosted field that already had the base name, such as the legacy document copy of a Page body, is replaced by the Markdown. Unless `full` is `true`, the redundant copies of the same body (`description_stripped`, `description_binary`, `description_json` and the matching `comment` copies) are left out. A Page `create` or `update` keeps the lean shape with `body_length` and `body_sha256` and carries no body at all. With `full` set to `true`, `raw` still converts the HTML fields, because the owner's rule is that agents never see HTML, but it keeps every other hosted field unchanged, including those body copies and a Page write's complete result. The facade verbs read the hosted HTML internally to check what they wrote and return only Markdown. A test runs recorded hosted results for work items, comments, Pages and Intake items through the verbs and `raw` and asserts that no result contains an `_html` field or a tag.

`task show` and `task list` return a task's Markdown body in a `description` field when `fields` names `description`. The older name `description_html` is still accepted as a deprecated alias for the same request and returns the same `description` field. A client that talks to the hosted server without the facade has to convert Markdown to compact HTML itself, because the hosted server accepts only HTML.

## Connection and recovery

The facade opens its first hosted connection on demand. A dedicated task owns that connection and serializes complete operations, including writes followed by required verification. Read and lifecycle name caches last for that connection. A failed operation closes the connection and the next request creates another, except when the refusal is a settled answer rather than a transport problem: a usage error, a task-changed conflict, a failed readback, a definite HTTP 4xx refusal or a Plane rate limit keeps the connection, so the next request skips the handshake and the one-second pacing wait. Keeping the connection after a rate limit also avoids spending more requests on a new handshake while the limit is still in force. A rate limit reaches the agent as a tool error that says `Plane rate limit exceeded (HTTP 429)`, how many seconds to wait when Plane gives that number, and that a read can be repeated but a write needs a check of the remote state first. A successful hosted delete answers with an empty body, so the connection confirms it with one paced `retrieve` call on the same tool, when the tool has that action, and reports `{"deleted": true}` once Plane answers 404, or `{"deleted": true, "confirmed": false}` when no confirming read is possible. The facade does not retry a rate-limited request itself. Each request reads the local configuration once and hands that reading to the connection owner. If the owning task ends while requests are still queued, a request that was never sent fails with a message saying that nothing changed and that it can be repeated, while only the request that was in flight reports that its remote outcome must be checked. A write's uncertain outcome requires checking the remote state before retrying it.

A hosted delete answers with an empty body, so the facade confirms it with a read. For every tool that has a `retrieve` action, the facade first reads the object once, to prove that this key could read it, and only then sends the delete. If that first read is refused with HTTP 403 or 404, the delete is not sent, nothing changes on the remote, and the error says so. After an empty delete, Plane answers the confirming read with HTTP 404 or, for deleted work items, Intake items and Pages, often with HTTP 403 ("You don't have permission to view this page"), and the facade accepts either as proof and returns `{"deleted": true}`. A confirming read that still returns the object is reported as "delete not confirmed", and any other failure stays uncertain. A 403 alone is never proof, because Plane also uses it for objects the key may not read; that is why the first read is required. The extra read costs one request from the shared budget.

### The rate budget

The toolchain keeps a local rate budget so that it waits before Plane refuses a request instead of after. Plane Cloud allows 60 requests a minute for each API key and answers further requests with HTTP 429, but it sends no rate information on successful responses. Every hosted request, including the handshake and each call a verb makes, is therefore counted in a sliding one-minute window. The budget defaults to 45 requests a minute and can be changed with `PLANE_RATE_BUDGET`, a whole number from 1 to 60. A request that would exceed the budget waits until the window has room, and it is never retried after an uncertain outcome, because the budget only delays a request before it is sent. The facade and the CLI processes on the same machine share the count through a small state file at `${XDG_CACHE_HOME:-~/.cache}/plane-toolchain/rate-<hash>.json`. The file holds only call timestamps, an optional blocked-until time and a one-way hash of the workspace slug in its name; it never holds credentials or remote data. Where file locking is unavailable, such as on Windows, or the cache directory cannot be used, each process counts on its own and prints a one-line warning to standard error. When Plane still answers HTTP 429 with a `Retry-After` value, the shared window is marked exhausted until that time, so every local process waits. The counter cannot see calls from other machines or from other clients that share the key; those are still handled by the HTTP 429 reporting described here.

A facade result gains a short `rate` note only when the call was delayed by the budget or fewer than 10 requests remain in the window, so ordinary responses cost no extra tokens. The note is `{"used": <requests counted in the window>, "budget": <budget>, "waited": <whole seconds spent waiting>}`. It is added only to results that are JSON objects, as an extra `rate` key. Lists and plain-text results keep their exact shape and never carry the note, even when a delay happened.

Every request checks the local enable switch. Disabling an already-running facade closes its hosted connection and returns `Plane integration disabled`. Re-enabling it permits the next call to connect. Changed local configuration also selects a fresh connection. Restart the client to supply changed inherited environment values. Credentials remain in the launching process environment, including across reconnects.

## Starting the facade directly

The supported way to start the facade is `templates/project/plane.sh mcp` (or `.plane/plane.sh mcp` in an installed project). The launcher finds the toolchain, reads the project configuration, exports `PLANE_PROJECT` from `config/local.env` when it is not already exported, supplies `PLANE_API_KEY` from the environment or sops and runs `uv run --locked python -m plane_toolchain.facade`. Running that module yourself, for example from a benchmark harness, also works when the environment already holds the project settings (`PLANE_WORKSPACE`, `PLANE_PROJECT`) and `PLANE_API_KEY`. If the switch is enabled and those settings are missing or invalid, the facade exits at start-up with a message that names the problem and points to the launcher, instead of failing every later call with a generic error.

When the switch is enabled, the facade requires `PLANE_PROJECT` in its own process environment. A value that only appears in a `config/local.env` file does not count, and an empty value counts as missing. Without it, the facade refuses to start with `PLANE_PROJECT must be set in the facade's environment`, and a request made after the variable has gone is refused before anything is sent to Plane. This rule stops a facade that was started without the launcher from silently working in whichever project the toolchain checkout's own configuration names. A disabled facade still starts without a project. With `PLANE_PROJECT` set, a call that names its own `project` still works in that other project. An installed project whose `.plane/plane.sh` predates this rule does not export the variable, so run `mise run owner:project:update -- /path/to/project` from the toolchain after upgrading; update replaces the earlier shim with the current one. The command-line interface is unchanged: it still reads `PLANE_PROJECT` from `config/local.env` and accepts `--project`.

When a request fails because the transport task was cancelled, the failure message ends with `(cause: ...)` and lists the exception class names that caused it, for example `(cause: CancelledError)`. Only class names appear, never message text, so credentials and remote content stay out of the message. Hosted rate limits and `-32603` server errors surface this way too, so check for them before suspecting the entry point.

## Contract check and registration

This command compares the hosted tool listing with the names and arguments used by the core.

```sh
mise exec -- uv run --locked python -m plane_toolchain.facade --check-contract
```

The hosted description of each tool lists the arguments of every action, for example `retrieve (project_id, module_id)` or `create (project_id, name; optional description, ...)`. The check compares each contracted action with its own list, so it notices when one action stops accepting an argument that another action of the same tool still has. An action that the description does not list is compared with the tool's whole schema properties instead, which is a weaker check. A successful check prints a compact JSON status, and its `fallback` entry names every action that only had the weaker check. A missing tool, action or argument produces a non-zero exit status.

The same check also runs without any flag. Each time the facade starts a session it checks the contract once in the background, after the hosted connection is open, and writes a single warning to standard error if it finds drift. The warning never fails or delays a request, and nothing is checked when the project is disabled. This catches a hosted change on the next session instead of when a verb first fails, and it needs no scheduled job or extra credentials, because the facade already holds the connection. `--check-contract` stays the strict mode for upgrades and scripts, since it exits non-zero. Library errors are mapped to fixed messages, keeping transport bodies and credentials out of logs.

[Configuration](configuration.md) describes client launch and environment injection. After a registration change, restart the client session. To roll back this repository's registration, restore the hosted HTTP entry at `https://mcp.plane.so/http/mcp` in `.mcp.json` and `.codex/config.toml`, then restart and sign in with OAuth.
