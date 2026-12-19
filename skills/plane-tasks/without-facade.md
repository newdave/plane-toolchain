# Without the facade
Prefer the facade whenever the client can run it. A client that reaches only the hosted Plane MCP server pays several times the tokens, so keep each call small.

- Pass sparse `fields` on every read that supports them, and read one task with `retrieve_by_identifier` plus `fields`.
- Resolve project, state, label and member UUIDs once per session and reuse them.
- A write response that returns the stored object verifies the write; do not read it again.
- Use `count` and PQL, such as `stateGroup IN openStates()` or a `title` match, instead of listing and filtering locally.
- A client without the facade must convert Markdown to compact HTML itself, because the hosted server accepts only HTML. Leave no whitespace between tags, and use `comment_html` for comments.
- Retrieve the complete Page or task body before replacing it, and keep the unrelated content.
- Never write from tokenade-folded output. Recover the folded value with `tokenade expand-ref <hash>`, using `--grep` or `--prompt` first.
