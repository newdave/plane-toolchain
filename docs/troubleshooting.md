# Troubleshooting

Find the message you see below. Each entry quotes it from the code, gives the cause and says what to do. For setup details, see [configuration](configuration.md) and [project install](project-install.md). In an installed project, `bash .plane/plane.sh doctor` finds most configuration problems on its own. It reads files only and makes no network call.

## The integration is disabled

```text
plane: Plane integration disabled; use mise run plane:enable
```

In an installed project the hint reads `use .plane/plane.sh enable`. A running facade answers `Plane integration disabled`. The switch `PLANE_ENABLED` is not `true`. The default is disabled, and a new install starts with `PLANE_ENABLED=false` in `config/local.env`. Run `mise run plane:enable` in this repository or `bash .plane/plane.sh enable` in an installed project, then restart the client. An exported `PLANE_ENABLED` overrides the file, so clear it if enabling changes nothing. `plane: Invalid PLANE_ENABLED` means the value is neither `true` nor `false`. `status` prints `invalid` in the same case.

## A helper file or the toolchain is missing

```text
<project>/.plane/lib/key.sh is missing; run the installer's update command to restore it (see docs/project-install.md).
plane-toolchain not found; set PLANE_TOOLCHAIN in config/local.env, or deploy it at ...
refusing PLANE_TOOLCHAIN inside the project (<path>); deploy plane-toolchain outside it
```

The launcher exits with status 1 and starts nothing. The first message names a helper in `.plane/lib/` that was deleted or never committed. Run `update` for the project to restore it, and commit the helpers together with the launcher. The second message means no toolchain sits in any searched location. Extract a release archive into `${XDG_DATA_HOME:-$HOME/.local/share}` or set `PLANE_TOOLCHAIN` in the ignored `config/local.env`. The third message is a safety rule, because a pull request must not point the launcher at code inside the repository. Move the toolchain outside the project. See [Toolchain location](project-install.md#toolchain-location).

`plane-toolchain needs Python 3.11 or newer as python3 on the path` means the system `python3` is too old or missing. The session hook reports the same problem as `Plane: invalid (...)`.

## No API key, or sops cannot decrypt it

```text
PLANE_API_KEY not found. Set it in the environment, or keep it in a sops-encrypted file with sops on the path and an age key (...).
Candidate files: ...
Existing files tried: ...
plane: Missing or invalid PLANE_API_KEY
```

The launcher found no key in the environment and no candidate file that sops could decrypt. The `Existing files tried` line shows which files exist. If it says `none`, create `config/plane.enc.env` with `PLANE_API_KEY` or export the variable. If a file is listed, check that `sops` is on the path and that the age key is available as `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE` or the default sops age keys file. `Missing or invalid PLANE_API_KEY` comes from the toolchain itself and means the value is empty or contains whitespace or non-ASCII characters, which usually points to a pasted key with a trailing newline. See [The API key](configuration.md#the-api-key).

## Wrong or missing project or workspace

```text
plane: PLANE_PROJECT must be a UUID
plane: Invalid PLANE_WORKSPACE
PLANE_PROJECT must be set in the facade's environment
plane facade cannot start: ...; start the facade with templates/project/plane.sh mcp (or .plane/plane.sh mcp), which reads the project configuration and supplies PLANE_API_KEY
```

`PLANE_PROJECT` must be the project UUID, and `PLANE_WORKSPACE` must be the workspace slug (letters, digits, hyphens and underscores). Set both in `config/local.env`. The facade needs `PLANE_PROJECT` in its own environment, and a value found only in a file does not count unless the launcher exported it. Start the facade through the launcher instead of running the module yourself. See [PLANE_PROJECT and the facade](configuration.md#plane_project-and-the-facade). The CLI also accepts `--project YOUR_PROJECT_UUID` for one command.

## HTTP 403

```text
Plane refused access (HTTP 403): check PLANE_PROJECT and that the API key can see that project
```

Plane answered 403. The key may belong to a user who is not a member of the project, `PLANE_PROJECT` may name a different project, or the object may have been deleted, because Plane also answers 403 for a deleted object. Check the project UUID, then check the key's access in the Plane workspace. The CLI exits with code 4. A `Plane delete not sent: the object could not be read first (HTTP 403 or 404)` refusal means the toolchain would not delete something it could not read, and nothing changed.

## HTTP 404 and objects that are not found

```text
Plane refused the request (HTTP 404); nothing was changed on the remote
Task not found; nothing was changed
Page not found
```

The identifier, UUID or project is wrong, or the object is in another project. A task identifier such as `ABC-12` carries its own project, so it must match the project you are working in. Plane also answers 404 when a comment belongs to another task. List the objects with `task list` or `page list` and use the exact identifier. A 4xx refusal always says that nothing was changed.

## Archived objects

```text
Page is archived
Archive the Page first with page archive; Plane deletes only archived Pages
Plane refused the archive (HTTP 400). Nothing was changed
```

Plane answers a retrieve of an archived task or module with 404, so an archived object looks missing. An archived Page stays readable, and a section edit on it stops with `Page is archived`. A section edit on a locked Page stops with `Page is locked`. Delete verbs on a Page need it archived first. Plane archives only a completed or cancelled module, and it refuses the archive of a task in a state it does not allow with HTTP 400. Change the state first. Archive and delete verbs also need `destructive` (see below). `task show` cannot read an archived task, so use `task archived` to list archived tasks and `task unarchive` to restore one. `module show` falls back to the archived list by itself, `module list --archived` lists archived modules, and `module unarchive` restores one when the owner's switch is on.

## Rate limiting and HTTP 429

```text
Plane rate limit exceeded (HTTP 429): wait 30 seconds before retrying; a read can be repeated, but check the remote state before repeating a write
```

Plane Cloud allows 60 requests a minute for each API key. The toolchain keeps a local budget of `PLANE_RATE_BUDGET` requests a minute (45 by default) and waits before it exceeds it, so you meet this message when other clients share the key or when the budget is set too high. Wait for the stated time and repeat a read. For a write, read the object first, because the request may have been applied. See [the rate budget](cli.md#the-rate-budget).

## A write with an uncertain outcome

```text
Plane MCP request failed; remote outcome must be checked
Plane MCP tool failed (HTTP 500); remote outcome must be checked
Task created with id ABC-12; verification or follow-up failed. ... Inspect it before retrying
Task update incomplete: applied ...; ... Inspect the task before retrying
write not confirmed by readback; check the remote state
```

The request left the machine but the toolchain could not prove what happened. The CLI exits with code 4 for a failed request and 5 when the readback did not confirm the write. Read the object before you repeat the command, because a blind retry can duplicate a task or a comment. Where one task update or create changes several fields, the message lists what was applied and what was not attempted. The toolchain settles some uncertain writes itself by reading the field back, as [decision 0009](decisions/0009-settle-uncertain-writes-by-reading-back.md) describes. [Request translation and verification](request-translation.md) explains how each write is checked. A failed Page update also prints `Pending Markdown:` followed by your unsent text, so you can repeat it without retyping.

`plane: interrupted; remote outcome must be checked` (exit code 130) means you stopped a write with Ctrl-C. Check the remote state the same way.

## A conflict on a section edit

```text
Task description changed since it was read; read it again and repeat the edit
Page changed since it was read; read it again and repeat the edit
```

The hosted update takes no version precondition, so the toolchain rereads the body immediately before it writes and refuses when another client changed it. Nothing was written. Read the task or Page again and repeat the edit. The CLI exits with code 6.

## A refusal for a missing destructive flag or the owner's switch

```text
Destructive hosted action; pass destructive true only when asked
task state_create is refused: it needs the owner's switch PLANE_AGENT_CONFIG_WRITES=true in the project's config/local.env. Only the owner sets that value; a tool argument or an environment variable cannot turn it on. Nothing was sent to Plane
```

Both are usage refusals with exit code 2, and neither sends anything to Plane. Archive, delete and unlink verbs, and removals through `raw`, need `--destructive` on the CLI or `destructive` set to the JSON boolean `true` in the facade, and only when the owner asked for the removal. The owner's switch guards Intake triage, the project verbs that change shared settings and the state and label verbs. Only the owner adds `PLANE_AGENT_CONFIG_WRITES=true` to the git-ignored `config/local.env`. An exported variable does not count. See [the owner's switch](configuration.md#the-owners-switch-for-agent-writes).

`Intake is not enabled for this project; the owner turns it on in the project's features settings` and `Plane refused the request (HTTP 4xx): this feature is not enabled for the project` mean the project feature itself is off in Plane.

## Hosted contract drift

```text
Hosted contract missing ...
plane facade: hosted contract check: ...
```

The hosted MCP server changed a tool, action or argument that the verb core uses. The facade logs the second line once per session at start-up and keeps working. Run `mise exec -- uv run --locked python -m plane_toolchain.facade --check-contract` to see the full result. It exits with 1 when the contract is missing. Update the toolchain to a release that matches the hosted contract, and use `raw` for an action that has no verb in the meantime. See [Checking the hosted contract](configuration.md#checking-the-hosted-contract).

## The facade refuses the endpoint, or a redirect appears

```text
Facade requires the hosted Plane API-key endpoint
Plane MCP endpoint answered with a redirect; check PLANE_MCP_URL
```

The facade accepts only `https://mcp.plane.so/http/api-key/mcp` or a loopback address. Remove `PLANE_MCP_URL` from the facade's environment or point it at the default. A redirect means the configured address is not the API-key endpoint. The client never follows it, so the key is never sent elsewhere.

## Exit codes

The CLI uses these exit codes:

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 2 | Usage error or refusal: bad arguments, a missing `destructive` flag, the owner's switch, or an object that is not found |
| 3 | Configuration: the integration is disabled or a setting is invalid or missing |
| 4 | Host failure: a refused or failed hosted request, including HTTP 403 and 429 |
| 5 | A write was not confirmed by readback, or a multi-step write stopped part way |
| 6 | A conflict: the object changed since it was read |
| 130 | Interrupted |

The launcher exits with 1 when it cannot start (a missing helper, toolchain or key) and with 2 for a usage error. `doctor` exits with 1 while a problem remains. `facade --check-contract` exits with 1 on a missing contract. The full table is in [reference](reference.md).
