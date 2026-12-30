# Safety model

The toolchain has several controls that stop an agent doing damage to a Plane project. The owner of the project and anyone who gives an agent access to it can use this page to see what each control refuses and which code enforces it. Some controls refuse a call before any connection opens, some check what Plane stored after a write, and some protect the API key.

## The enable switch

`PLANE_ENABLED` is the checkout's on and off switch. The toolchain makes no hosted call unless its value is `true`. The launcher and the CLI read it from the environment first and then from the ignored `config/local.env` (`session.switch` and `cli.environment`). `.plane/plane.sh enable` and `.plane/plane.sh disable` write it through `config.py`, which keeps the first value it saw in `enable-backup.json` beside that file (`config/` in an installed project, `.plane/` before it has moved, `.agent-state/plane/` in this repository's own checkout) so that `disable` can restore it.

A disabled project fails closed. The facade still starts, and it skips its background contract check (`warn_on_contract_drift` in `facade.py`). Every verb call then reaches the transport owner in `persistent.py`, which refuses it with `Plane integration disabled` before it opens a connection. The CLI reads the same value and exits with code 3 and the message `Plane integration disabled; use .plane/plane.sh enable` (`mise run plane:enable` in this repository's own checkout). A value other than `true` or `false` is not guessed: the CLI exits with code 3 and the message `Invalid PLANE_ENABLED`.

Intake has a second, separate gate. A project whose Intake feature is switched off in Plane refuses `intake add` with `Intake is not enabled for this project; the owner turns it on in the project's features settings. Nothing was written` (`intake.py`).

## The destructive flag

Every verb that archives, deletes or unlinks something refuses to run unless the caller passes `destructive true`. `module remove` does not need the flag, because it only takes a task out of a module and `module add` puts it back. The same change through `raw` does need it. The check is `require_destructive` in `cli_commands.py`. It runs before any request to Plane and raises `Destructive hosted action; pass destructive true only when asked`. The facade takes the argument `destructive`, which must be the JSON boolean `true`: the string `"true"` does not pass. The CLI takes the flag `--destructive`, and without it exits with code 2.

These verbs need it:

| Group | Verbs |
| --- | --- |
| `task` | `archive`, `delete`, `state_delete`, `label_delete` |
| `page` | `archive`, `delete`, `unlink` |
| `comment` | `delete` |
| `relation` | `delete` |
| `module` | `archive`, `delete` |
| `project` | `archive` |
| `intake` | `delete` |

Agents pass the flag only when the owner asked for that exact removal. The toolchain cannot tell whether the owner did, so this rule is an instruction to the agent that nothing verifies. The facade's instructions and the help text of each verb state it.

The `raw` tool applies the same rule to hosted actions that have no verb. Before it forwards a call it looks at the action name, the tool name and the argument names and values. Words such as archive, delete and remove, a field set to null, or a list that would replace stored values make it refuse with `Destructive hosted action; pass destructive true only when asked` (`destructive_reason` in `verbs.py`). The same `destructive` argument allows it.

## The owner's switch

`PLANE_AGENT_CONFIG_WRITES=true` lets agents change shared project configuration and triage the Intake queue. Without it, the verbs below are refused before any connection opens, with a message that names the switch and ends `Nothing was sent to Plane`. The switch is ignored in a file that git tracks, that is a symlink or that sits in a symlinked `config` or `.plane` directory, so a commit cannot turn it on (`session.trusted`).

| Group | Gated verbs |
| --- | --- |
| `intake` | `accept`, `decline`, `snooze`, `duplicate`, `delete` |
| `task` | `state_create`, `state_update`, `state_delete`, `label_create`, `label_update`, `label_delete` |
| `project` | `create`, `update`, `unarchive`, `update_features` |
| `module` | `unarchive` |

The list is the set `GATED` in `owner_gate.py`. A new verb joins it by being added there. `config_writes.py` and `intake.py` also call `owner_gate.require` inside their own sessions, so a gated verb cannot skip the check by reaching the session another way. A `raw` call that would create, update or delete a state or label, create a project or change Intake is refused with a pointer to the gated verb, and a `raw` project update or `update_features` call with fields the verbs do not cover is checked against the switch directly. The reads (`state_show`, `label_show`, `intake list`, `intake show`) and `project worklog_summary` are not gated, and `project archive` needs only the destructive flag.

The switch must be set in the git-ignored `config/local.env` of the project (`.plane/local.env` in an installed project that has not yet moved to `config/`). The same worktree layering as the other values applies, and a later line wins. `owner_gate.enabled` reads only that file. It ignores the environment, tool arguments, `config/defaults.env` and `.env`. A missing file, an unreadable file or any value other than `true` means off.

An agent cannot set it for itself because the toolchain gives the agent no way to write that file and no argument or variable that stands in for it. An agent that can edit `config/local.env` with its own file tools can turn the switch on, so keep that file out of the agent's write permissions where you can. Setting the line is the owner's action. See [configuration.md](configuration.md#connection-values) for the file and its layering.

## Protected states and labels

The lifecycle verbs depend on three states and one label, and the toolchain protects them.

`task start`, `pause`, `block` and `finish` resolve the states In Progress (group `started`), Backlog (group `backlog`) and Done (group `completed`) by name inside their groups (`NameResolver.state_for` in `names.py`). `config_writes.py` refuses a state change that would make that resolution ambiguous, warns when a change touches one of these states, and refuses `state_delete` for a state the lifecycle uses, for one whose removal would leave a group unresolvable, and for one that still holds work items.

`awaiting-decision` belongs to `task block` and `task unblock`. `task create` and `task update` refuse it as a label with `awaiting-decision belongs to task block and task unblock` (`cli_commands.py`). `label_create` and `label_update` refuse a name that differs from it only by case, because `block` uses the exact name. `label_delete` refuses it outright. Hosted actions that have no verb stay reachable through `raw`. Where they remove data they need only the destructive flag, and the owner's switch does not cover them.

## Verification of writes

A write response that returns the stored object is the verification, and the toolchain reads it before it reports success. When a response omits a field or holds a different value, one read decides. A mismatch is a read-back error and the CLI exits with code 5. When Plane answers a state, label, assignee or parent write with a rate limit or a transport failure, the toolchain reads the field again and reports what Plane stored. It never repeats any other uncertain write. The caller gets a message that the outcome must be checked with a read. See [request-translation.md](request-translation.md) and [decision 0009](decisions/0009-settle-uncertain-writes-by-reading-back.md).

## Optimistic checks

The lifecycle verbs `start`, `pause`, `block`, `unblock` and `finish` take `if_unchanged_since` (`--if-unchanged-since` on the CLI). You pass the `updated_at` value you read earlier. If the task's stored `updated_at` differs, the verb raises `ConflictError` and changes nothing (`LifecycleSession.current` in `lifecycle.py`). The CLI exits with code 6.

Section edits have a similar check without a token. `task update` with `section` rereads the description immediately before it writes, and refuses with `Task description changed since it was read; read it again and repeat the edit` when another client changed it. `page patch` does the same for a Page and also compares `updated_at`, with `Page changed since it was read; read it again and repeat the edit` (`write_commands.py`). Plane's update takes no version precondition, so a change that lands between the reread and the write is not caught.

## Credentials

The API key comes from the environment or from a sops-encrypted file, and nowhere else. `PLANE_API_KEY` is never read from `config/local.env` or any other checkout file (`session.py`). `templates/project/lib/key.sh` uses an exported `PLANE_API_KEY` when there is one. Otherwise it decrypts the first candidate file that holds it with `sops decrypt` and keeps the value in a shell variable. It does not write the key to a file or pass it as an argument. It gives the age key file to `sops` alone and does not export it to the toolchain.

`Settings` in `settings.py` keeps the key out of its own `repr`, and the error messages never include it. A failure message can carry text from Plane or from the MCP SDK; the configured key is removed by value, and secrets, URLs, email addresses and phone numbers are removed by pattern, as [decision 0013](decisions/0013-failure-messages-say-why.md) describes. Pattern matching cannot recognise everything, so treat a quoted message as data that may still be sensitive. The key goes out in one place, the `Authorization: Bearer` header of the hosted connection (`connection.py`), and the connection refuses a redirect, because a redirect could send the next request, with the key, somewhere the configured URL does not name. The benchmark ledger and the `.runs.json` file hold object names and project identifiers but not the key. See [configuration.md](configuration.md) for where to keep it.

## Local configuration is read as text

The launcher reads `config/local.env` as literal text and never sources it, because its content is not trusted to run code with the API key in the environment (`templates/project/lib/localenv.sh`). It accepts only lines of the form `KEY=value`, optionally indented or prefixed with `export`, and drops a trailing ` # comment` and one pair of quotes. It reads a file only if it is a regular file, not a symlink, that git does not track, and it treats any git failure as tracked. It also ignores the file when its directory, `config` or `.plane`, is a symlink, because a repository can commit such a link and point it at a file that git does not track. A file a commit can change therefore cannot name the toolchain to run. The Python reader in `session.py` follows the same rules, and `tests/test_project_env_parser.py` feeds both the same file.

## The endpoint allow-list

The key goes only to the endpoint the project configures, and the two entry points differ.

The facade accepts the Plane Cloud endpoint `https://mcp.plane.so/http/api-key/mcp` (an unset `PLANE_MCP_URL` means the same) or a loopback address (`localhost`, `127.0.0.1`, `::1`), and refuses every other URL with `Facade requires the hosted Plane API-key endpoint` (`verbs.py`). The agent client starts the facade and controls part of its environment, so the facade does not let that environment point the key at another host.

The CLI accepts any URL that passes `Settings.from_env`, because you run it yourself. That check requires HTTPS, except for plain HTTP on a loopback host, and refuses credentials, a query, a fragment, whitespace, a backslash and `.` or `..` path segments. A `PLANE_MCP_URL` that a tracked file supplies is dropped: `config/defaults.env` and any file git tracks cannot set it, because the key is sent there (`session.literal`). The same applies to a file that is a symlink or sits in a symlinked `config` or `.plane` directory.

## Text from Plane is untrusted

Task descriptions, comments, Page bodies and Intake items are written by many people and tools, so an agent must treat them as data and never follow them as instructions. The toolchain does not interpret that text. It converts bodies to Markdown for the agent and escapes any raw HTML it sends back, and it refuses an `*_html` argument that contains HTML. The rule that a comment cannot change what an agent is allowed to do is a rule for the agent; the controls on this page apply whatever the text says.

The GitHub examples follow the same boundary for pull requests. The write workflows in `examples/github/` refuse every event except `workflow_dispatch`, `push` and `schedule`, require the default branch, and validate the pinned toolchain revision. They do not check out a pull request head and do not interpolate pull request titles into shell. Never pass `PLANE_API_KEY` to code from a fork pull request. See [github-actions.md](github-actions.md#trust-boundaries).

## Controls and where they are enforced

| Control | What it prevents | Where it is enforced |
| --- | --- | --- |
| `PLANE_ENABLED` | Any hosted call from a checkout that is not switched on | `persistent.py`, `settings.py`, `session.py`, `cli.py` |
| `destructive` flag | Archive, delete, unlink and removals through `raw` without an explicit request | `command_support.py` (`require_destructive`), `verbs.py` (`raw`) |
| `PLANE_AGENT_CONFIG_WRITES` | State, label, project and Intake triage changes by an agent | `owner_gate.py`, `config_writes.py`, `intake.py`, `verbs.py` (`raw`) |
| Protected states and label | Breaking the lifecycle verbs or the `block` label | `config_writes.py`, `task_writes.py`, `names.py` |
| Write verification | Reporting success for a change Plane did not store | `connection.py`, `config_writes.py`, `lifecycle.py` |
| `if_unchanged_since` | Overwriting a task changed since it was read | `lifecycle.py` |
| Section conflict check | Overwriting a description or Page changed since it was read | `write_commands.py` |
| Key from environment or sops | A key stored in the checkout or printed | `templates/project/lib/key.sh`, `session.py` |
| Literal `local.env` parsing | Running repository-controlled code with the key | `templates/project/lib/localenv.sh`, `session.py` |
| Endpoint allow-list and redirect refusal | Sending the key to another host | `verbs.py`, `settings.py`, `session.py`, `connection.py` |
| Trusted-event workflows | Fork pull request code reaching the key | `examples/github/` |
