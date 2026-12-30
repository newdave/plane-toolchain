# Changelog

All notable changes to this project are documented here. Versions follow
[Semantic Versioning](https://semver.org/) (0.x: minor releases may change behaviour).
[release-please](https://github.com/googleapis/release-please) writes each release section
from the Conventional Commits merged since the previous release, so do not edit it by hand.

## Curated notes before release automation

These notes were written by hand for the changes since v0.5.1 and are kept for reference. The
generated v0.6.0 section below covers the same commits, so these notes can be deleted at any time.

### Added

- GitHub releases now include downloadable MCP integration archives (PTC-202).

- Facade validation (PTC-197): revalidate queued JSON arguments after an enable-switch change, expose verified task metadata updates, and keep raw-only task/Page updates reachable with explicit rejection of mixed covered/raw-only mutations.

- Plane facade (PTC-197): five local stdio tools share the CLI verb core, enforce the enable switch and strict JSON arguments, reuse one hosted session, and expose a read-only schema contract check. Project client registrations use the facade and environment-only API-key authentication.

- Community files: a code of conduct, a support guide, issue forms for bug reports and requests, and `CODEOWNERS`. The README now lists what the toolchain provides, the decision records and these files.
- Documentation refresh: the CLI guide describes how each write is confirmed (decision 0007), shows the lifecycle commands through `mise run plane:cli`, and no longer says comments are HTML only. The contributing, configuration and workflow guides use the same verification rule, and the security policy names the latest release as supported.
- Page section patching (PTC-196) accepts Markdown replacements and appended sections, preserves other Page elements and text, and verifies the stored update response.

- Task lifecycle verbs (PTC-195) apply start, pause, block, unblock and finish transitions through the shared core, support optional snapshot conflict checks and recover partial comment/label/state transitions.
- Markdown task writes (PTC-194): task creation with layout validation, module/dependency assignment, section updates and shared Markdown conversion. Raw HTML input options retain their existing meaning.

- Lean read verbs (PTC-193) share a session cache and Markdown converter, project requested task fields, support section reads, bound lists with explicit complete pagination, and expose task counts from the CLI.

- CLI (PTC-75): `task list --pql FILTER` passes a Plane Query Language filter through unchanged (Plane Cloud Pro).

- Project installer (PTC-126, PTC-147): the installed shim has a `prompt` subcommand. `.plane/plane.sh prompt` prints a `source` line for `scripts/plane-prompt.zsh` with the project root and the toolchain path, so a consumer shell hook can run `eval "$(.plane/plane.sh prompt)"` instead of keeping a copy of the script. The status is read for the project (`PLANE_CONFIG_ROOT`) and the cache key follows the project's config files, now including `config/plane.enc.env`. Words are single-quoted, not `%q`-escaped, so zsh with `extendedglob` reads `^`, `#` and `~` in a path literally. The shim changed, so an installation made earlier reports it outdated; revert and apply again. Revert still accepts the old shim.
- Owner tasks (PTC-127, PTC-147): `owner:github-config:apply`, `revert` and `check` set, remove and report the `PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE` and `PLANE_PROJECT` Actions variables and the `PLANE_API_KEY` secret on a repository through `gh`. The key comes from the environment and goes to `gh secret set` on stdin, never argv, a file or output. Apply refuses names it did not set and variables edited since apply, writes the receipt directory's `.gitignore` (kept after revert; also covers the github-examples receipt) without following symlinks, records a receipt in a git-ignored directory (validated hashes, duplicate entries refused), and revert removes only what the receipt lists. The repository is always explicit (`[HOST[:PORT]/]OWNER/REPO`, no leading `-`, port kept), never `gh repo set-default`. See `docs/github-actions.md`.
- CLI Page link (PTC-168): `page link PAGE_ID --task REF` links a Page to a work item. The official Page attach action has no CE route and `ce_page` has no link action, so the route is a documented convention: a `workitem_link` whose URL is the Page's web address (built from the `PLANE_MCP_URL` origin by default, or the optional HTTPS origin `PLANE_WEB_URL`, plus `PLANE_WORKSPACE`, the project and the Page; links are read across all pages) and whose title is the Page name. It creates nothing when the URL is already linked, rereads the links and exits 5 if the URL is missing. No Page edit and no deletion path. `docs/agent-workflow.md` names the route.
- MCP compat check (PTC-164): `owner:plane-mcp-compat:check` prints the plane-mcp-server and plane-sdk versions installed in the MCP container and warns, without failing, when either differs from `TESTED_VERSIONS` in `mcp_deploy.py` or cannot be read. The shipped remote program text changed, so the host program digest differs until the new program text is copied. Owner step: run `owner:plane-mcp-compat:check` against the host. The probe is bounded to 30 s.
- SDK contract test (PTC-165): plane-sdk 0.3.3 is a locked dev dependency, and `tests/test_sdk_contract.py` asserts that every private SDK method `ce_tools.py` calls through `sdk_private` exists on the real client, so an SDK bump that removes one fails CI before deployment. A Renovate plane-sdk bump also fails the version-consistency test until `TESTED_VERSIONS` is bumped with it.

### Changed

- Page creation (PTC-196) accepts Markdown and an optional parent, verifies the create response and returns compact identity metadata.

- Comment creation (PTC-194) verifies the stored body from its create response and accepts Markdown input.

- Tests (PTC-107, PTC-109): exercise the Actions example and workflow installer in process, covering their validation, readback and refusal paths. Both scripts reach 100% coverage and the Cloud-only coverage floor rises from 93% to 96% (measured 96.57%). Pin shfmt 3.13.1 so the installer formatting compatibility test runs in CI.
- plane-tasks skill (PTC-201): the skill now sends agents to the live tool schemas and `get_pql_reference`, keeping the two PQL notes that reference lacks. This reduces the skill from 19,246 to 15,083 bytes. Earlier installations report the skill outdated. Run revert, then apply, to get the new skill. Revert still accepts the old skill.

- Docs (PTC-192): ADR 0007 (Accepted) records a local MCP facade and verb core in front of the hosted Plane MCP server, API-key authentication for agents once the facade ships, Markdown in and out through `markdown-it-py` and `markdownify`, and the order and gates of the work. In force now: a hosted create or update response that returns the stored object verifies that write, so agents no longer reread after it; a call that returns nothing or fails still needs a read. `AGENTS.md` and `docs/agent-workflow.md` say so. The `plane-tasks` skill and the consumer `AGENTS.md` template are unchanged until PTC-199. No code change.
- Hard cutover to Plane Cloud Pro (PTC-75): Claude Code and Codex connect to the hosted OAuth endpoint `https://mcp.plane.so/http/mcp` directly; the API-key bridge is gone. `PLANE_MCP_URL` defaults to the API-key endpoint for the CLI and CI. `page link` attaches the Page with `page attach_to_workitem` instead of adding a work item link, and prints `created`, `page_id` and `title`; `PLANE_WEB_URL` is removed. The project installer writes the OAuth MCP entry and the shim loses its `mcp` subcommand, so earlier installations report outdated; revert and apply again (revert still accepts the earlier shim, skill and MCP entries). See `docs/decisions/0006-hard-cutover-to-plane-cloud-pro.md`. Superseded in the same release by the local stdio facade (PTC-197): agents now start `bash .plane/plane.sh mcp`, which authenticates with an API key, rather than connecting to the OAuth endpoint.
- Plane Cloud cutover (PTC-187): the `plane` CLI calls the official `page` and `workitem_relation` tools instead of `ce_page` and `ce_workitem_relation`, so `page` and `relation` work against the hosted MCP server at `https://mcp.plane.so/http/api-key/mcp` through the unchanged API-key bridge. `page list` follows pagination. When `PLANE_MCP_URL` is on `mcp.plane.so`, Page links default to the `https://app.plane.so` web origin. The `plane-tasks` skill and `AGENTS.md` direct agents to the official `page`, `intake`, `workitem_type` and PQL routes; Page and relation deletion stay off limits unless the owner asks. The skill changed, so an installation made earlier reports it outdated; revert and apply again (revert still accepts the old skill). A checkout still pointed at CE exits 4 on `page` and `relation`. The CE extension code is unchanged until PTC-188. See `docs/decisions/0005-plane-cloud-cutover.md`.

- Docs (PTC-167): ADR 0004 (Proposed) evaluates Plane CE v1.5.1 and plane-mcp-server v0.3.7 for retiring the CE extensions. From source, `intake-issues/<id>/status`, a `dependencies/` relation route and key-auth Pages routes are all still missing, so `ce_intake`, `ce_workitem_relation`, `ce_page` and the Pages backend stay. No code change.
- Python pin (PTC-156): `mise.toml` now sets `UV_PYTHON` from the pinned mise Python (`{{ tools.python.version }}`), so uv builds and reuses `.venv` on the interpreter CI uses instead of keeping an older one that still satisfies `requires-python`. Renovate keeps updating the single pin in `mise.toml`, still capped below 3.15. Run `mise run setup` to recreate a stale `.venv`; `requires-python` is unchanged.
- `mcp-remote` 0.16.6 to 0.17.2 in `tools/mcp-remote`. The releases add OAuth fixes and options and fail a request whose response stream ends without an answer. The bridge's `--transport http-only`, `--silent` and `--header` flags are unchanged. Run `mise run setup` to install the new tree; until then the bridge refuses the stale one.
- Docs: `docs/extensions.md` records a source review of Plane CE v1.5.1, plane-mcp-server v0.3.7 and plane-sdk 0.3.3. Nothing the adapters use was removed or renamed, so `ce_tools.py` and `pages_backend.py` are unchanged and need no redeploy. The note lists the upstream behaviour changes (intake 403 for callers who are neither the creator nor an admin, `snoozed_till` stored as the day start, filtered relation lists) and the checks to run before redeploying on those versions.
- Project installer (PTC-143): earlier shims are recognised by one whitespace-normalised digest per version (line endings, indentation and trailing blanks only) instead of five raw digests, so any shfmt style matches and the 6 legacy templates and 28 shim fixtures are gone. A shim with a here-doc or multi-line quoted string is never normalised. Revert and the outdated notice behave as before.
- Coverage (PTC-134, PTC-138): the `fail_under` floor is raised from 81 to 93. The exec'd workspace-rename backend is now measured, and `scripts` and `examples/github` are in the coverage source. New tests cover the rename backend branches, `connection.py` and `session.py`.
- Pre-commit (PTC-137): now matches `mise run check` minus pytest. Shellcheck also covers `templates/project/*.sh`, and new hooks run `zizmor --offline` and `zsh -n scripts/plane-prompt.zsh`.
- CI (PTC-136): the `check` job keeps the mise tool cache (`cache: false` removed) and caches the uv download cache keyed on `uv.lock` and the npm cache keyed on `tools/mcp-remote/package-lock.json`, with SHA-pinned `actions/cache` v6.1.0. `release.yml` does not use these caches.
- Bridge (PTC-163): `scripts/plane-mcp.sh` picks the secrets file in one `if` on `PLANE_CONFIG_ROOT` instead of assigning it twice. The file chosen in each case is unchanged (main checkout fallback, installed project, its linked worktree, deprecated `.plane/plane.enc.env` with its warning, symlink refusal).

### Fixed

- Project installer (PTC-166, PTC-170): `plane-tasks` skills installed by earlier releases are now recognised by revert and the outdated notice, instead of being refused as changed since installation. A skill with a real content edit is still refused.
- Pages deploy (PTC-150): `apply` no longer reports "already applied" when `PLANE_LIVE_URL` changed since the deploy, and `check` reports the difference. Both compare the container's `CE_PLANE_LIVE_URL` with `PLANE_LIVE_URL` and never print either value. `apply` refuses with "run revert, then apply" (the same path as a source change); `check` fails with `Pages Live URL does not match PLANE_LIVE_URL`. The source digest and its label are unchanged, so receipts from earlier releases stay valid and the image tag is not rebuilt for a URL change. The shipped remote program text changed (new `live_url_matches`), so the owner should redeploy with the new release.
- Docs (PTC-157, PTC-158): `docs/project-install.md` names `config/local.env` for the toolchain path, `docs/github-actions.md` cites v0.5.1 and `ubuntu-26.04`, and the shipped `examples/github/*.yml` pin `runs-on: ubuntu-26.04` like CI; already-installed workflow examples now differ from their receipt, so `owner:github-examples:apply` refuses with "Installed examples are outdated or differ from this checkout; revert, then apply again" until the owner runs `owner:github-examples:revert` and then `owner:github-examples:apply` again. `docs/cli.md` and the `--priority` help say `none` only clears an existing priority and must never be set on a new task.
- Pages backend (PTC-160): `ProjectPagePermission` was read at CE tags v1.4.3 and v1.5.1. It reads the URL kwargs `slug`, `project_id` and `page_id`, which the `ce-pages` routes pass, so no gap existed. Startup now pins this: it parses the class source (comments, docstrings and `**kwargs` parameters do not count) and fails with a distinct message if the class reads any other kwarg, a non-literal one, or cannot be read. PATCH also checks the caller's project role in the view and refuses a guest or non-member with 403 before any page lookup, so update no longer depends on the permission class alone (stricter than CE, which lets a guest edit a page they own). `docs/extensions.md` records the kwargs and tags. `pages_backend.py` changed, so its payload digest changes: the owner must redeploy Pages (revert, then apply) with deployment authority. `RELEASED_ENTRY_POINT_DIGESTS` is unchanged until the next release.
- `ce_page` update (PTC-154): a `name` or `access` passed to update is refused before any request instead of being dropped silently, so a caller can no longer believe the page was renamed or its access changed. The `access` parameter now defaults to none (create still sends 1), which changes the tool schema in `tests/fixtures/ce_tools_surface.json`. A late-store digest mismatch now says the page changed after the update and asks the caller to compare the content before retrying, in the tool error and the backend's `on_difference`, as `docs/extensions.md` advises: if the update survived, a retry would only get 409. Update stays the only Page edit path. `ce_tools.py` and `pages_backend.py` changed, so both payload digests change: the owner must redeploy Pages (revert, then apply) and the MCP compat payload with deployment authority. `RELEASED_ENTRY_POINT_DIGESTS` is unchanged until the next release.
- Workspace rename (PTC-151, PTC-161): apply's slug and rows steps now emit a `progress` event every 500 rows scanned, so the 900 s snippet idle timer cannot kill a large apply that is only passing over unchanged rows. The slug-state probe without a journalled workspace id runs a new cheap `slugs` op (the slug checks of `check`, no row scan) instead of a full `check`. `slug_state` without a workspace id now reports from slug validation only, so it is no longer "unknown" when the row probe fails. `probe_models` reports a model the ORM does not carry as a `missing` mismatch instead of skipping it, and `slugs` runs under the `check:` marker so sweeps ignore it. The root-relative link match accepts `href` in any case and spaces around `=`. The shipped snippet text changed; no redeploy beyond the normal copy at the next run. The in-container kill of a hung `pg_dump` or `psql` (PTC-161) is not part of this change.
- Workspace rename (PTC-153, PTC-161): every container inspect in the rename helpers is now `docker inspect --type container`, so an image, volume or network with a service's name no longer counts as that container (a missing `State` was read as stopped). The `pg_dump`, `pg_restore` read-back and size `psql` now also run under `timeout` inside the database container (30 s past the client deadline), so a client kill no longer leaves a hung command running there. The Pages and MCP deploy helpers have the same untyped inspect and are unchanged. A db container without `timeout` is refused before the size probe and backup (`backup refused: the db container has no timeout command`); a size probe exit 127 is a refusal, not the 64 MiB fallback. The runbook's free-space line now says twice the database size, as the code does.
- Workspace rename journal (PTC-139): `append_journal` now loops on `os.write` until the whole line is written and raises before the fsync when a write returns 0 or fails, so a short write (for example near ENOSPC) is never acknowledged as a complete record. The snippet idle-timeout message now names `PLANE_RENAME_SNIPPET_IDLE_SECONDS`. The shipped remote program text changes (`append_journal` and the snippet runner), so the host program digest differs; no redeploy is needed beyond the normal copy at the next run.
- Evidence retry (PTC-147): a test now pins that a connection error whose text holds a status-like number (`:443`, `:503`) is retried and named a connection error in `_connected`, `preflight` and `classify`, never read as an HTTP status. `_status` already returned no status for connection errors, so the code is unchanged.
- Installer (PTC-155): `scripts/install_project.py` refuses a `PLANE_API_URL` that carries any userinfo. It rejected a username but let `https://:secret@host` through. The error text never echoes the URL.
- Action project input (PTC-149): `plane-pr-gate` and `plane-evidence` now say the `project` input is the project UUID, not an identifier, matching what `Settings.from_env` accepts. The docs examples use a UUID instead of `demo`, and the `plane-pr-gate` `plane-api-key` description no longer claims it may be empty. A test feeds the documented example values through `Settings.from_env`. No identifier lookup was added: the MCP offers no cheap project lookup used elsewhere in the code.
- Write examples (PTC-133): `release` is no longer a trusted event in `plane_event.py` or in the `plane-complete.yml` and `plane-comment.yml` precondition steps. A release run uses a `refs/tags/` ref, so the default-branch check refused it anyway. The error text and `docs/github-actions.md` now list only `workflow_dispatch`, `push` and `schedule`, and a test asserts a `release` event is refused.
- Relation plan (PTC-146): a related item whose project id is malformed (not a UUID) now makes `rows()` raise a `UsageError` naming the item, so the plan is refused before any write instead of crashing with a bare `ValueError`. It is not skipped: the cycle check cannot place the item, so it fails closed. A row with no project id is still treated as same-project.
- Relation plan (PTC-131): the cycle check no longer fetches related items that sit in another project. CE relations are workspace-wide, so a plan item with a relation to such an item made the project-scoped read fail and aborted the plan with exit 4 before any write. `rows()` now returns each related item's project, foreign items stay as edges in the cycle check (a cycle through one is still refused) but are never queued, and they do not count toward `MAX_ITEMS`. `ce_tools._relations` is unchanged and keeps its project-membership check. A cycle through a single foreign item is still refused; edges between two foreign items are not read, so longer foreign paths are not detected.
- Workspace rename revert (PTC-132): when preflight finds no restore is needed (the slug change never committed, or nothing was journalled), revert no longer stops the services or flushes the cache, so there is no needless outage and no forced logout of every user. A revert that restores still stops services, restores, flushes, starts and checks health as before, and the receipt steps are unchanged. The shipped remote program text changes (`revert_restore` and its docstring), so the host program digest differs; no redeploy is needed beyond the normal copy at the next run.
- MCP deploy (PTC-130): `apply` run again after a kill between the rewrite and `docker restart` (new `server.py`, pending receipt, container still on old code) no longer reports "already applied" without restarting. It now restarts the container and waits for health before writing the final receipt, and a failed health wait restores the backup and restarts, as a normal apply does. An already-final receipt stays side-effect free. The shipped remote program text changed, so the owner should redeploy with the new release.
- Evidence action (PTC-125): list and retrieve calls, the preflight reads and the opening of the MCP session now retry connection errors (`ConnectError`, `ConnectTimeout`) with the same 2, 4 and 8 s backoff as 429 and 5xx, so one dropped connection no longer fails the run with `Unexpected ConnectError`. A read that keeps failing reports the tool and action with `(connection error)`; a session that cannot open reports `Plane connection failed (connection error)`. Creates are still single-shot.
- Session URL guard (PTC-129): `tracked()` now returns False only when `git ls-files` exits 1 (not tracked). Any other git failure (such as exit 128 for dubious ownership or a corrupt repository) and a missing `git` inside a checkout (a `.git` entry in the file's directory or an ancestor) count as tracked, so `.env` and `config/local.env` no longer supply `PLANE_MCP_URL`, which receives the API key, when git cannot answer. Outside a checkout the file still counts as untracked. The path is resolved first (relative roots and symlinked directories find their checkout), a symlinked file counts as tracked, and the name is matched case-insensitively so a committed `.Env` covers `.env` on a case-insensitive filesystem.
- Project installer (PTC-145): a target whose `.claude/skills` is a symlink to its own `.agents/skills` (or the reverse) no longer fails with `refusing symlinked installation path`. Apply writes one `plane-tasks` skill copy at the real path and records only that path; a dangling link is followed. Directories under a symlink are never recorded as created, so revert never removes through a link. A skills link outside the target is still refused.
- Docs (PTC-135): the README says the `plane` CLI is implemented (see `docs/cli.md`) and lists `ce_page` update with list, read and create.

### Removed

- Self-hosted Plane CE support (PTC-75): the CE MCP extensions (`ce_tools.py`), the Pages backend and its deploy, the MCP compat deploy, the workspace rename tooling, `legacy.py`, the `scripts/plane-mcp.sh` bridge, `tools/mcp-remote`, the `owner:plane-mcp-compat:*`, `owner:plane-pages:*`, `owner:plane-workspace-rename:*` and `owner:plane-mcp-mounts:check` tasks, Node and the `plane-sdk` dev dependency, with their docs (`extensions.md`, `mcp-support.md`, `workspace-rename.md`).

## [0.31.0](https://github.com/newdave/plane-toolchain/compare/v0.30.0...v0.31.0) (2026-12-30)


### Added

* stop false write failures and say why facade calls fail ([#403](https://github.com/newdave/plane-toolchain/issues/403)) ([dd5faa3](https://github.com/newdave/plane-toolchain/commit/dd5faa3c7c953ec673d83d7905e839d21266dc28))

## [0.30.0](https://github.com/newdave/plane-toolchain/compare/v0.29.0...v0.30.0) (2026-12-19)


### Added

* **skill:** set a task to Done once its code change is committed (PTC-459) ([#394](https://github.com/newdave/plane-toolchain/issues/394)) ([f5b7f4f](https://github.com/newdave/plane-toolchain/commit/f5b7f4f1acffe3f83d211c0b933b289a4a7fa6a6))


### Fixed

* **ci:** reject AI attribution for any model name and trailer (PTC-435) ([#384](https://github.com/newdave/plane-toolchain/issues/384)) ([2e10084](https://github.com/newdave/plane-toolchain/commit/2e1008488de019673e57a8f551f3783d7c97a474))
* **cli:** list and check the group_by values of task count (PTC-429) ([#386](https://github.com/newdave/plane-toolchain/issues/386)) ([9b03582](https://github.com/newdave/plane-toolchain/commit/9b0358297a99ac7579545fc9c19fdf2391a1f987))
* correct the documentation and the code it disagreed with (PTC-410) ([#362](https://github.com/newdave/plane-toolchain/issues/362)) ([d0d4f3c](https://github.com/newdave/plane-toolchain/commit/d0d4f3c56773788da4b8bd26afcd346403560e50))
* **dev:** keep commits added after the merge when git:land-pr cleans up (PTC-414) ([#366](https://github.com/newdave/plane-toolchain/issues/366)) ([7c541e5](https://github.com/newdave/plane-toolchain/commit/7c541e52c24a6139d3f7d1582e517cd5d94f4307))
* **dev:** run the tests a change needs and trust the recorded CI result (PTC-426, PTC-434, PTC-456) ([#393](https://github.com/newdave/plane-toolchain/issues/393)) ([b08717f](https://github.com/newdave/plane-toolchain/commit/b08717fe5b5df08497d0a6e4634c6bcb31dc1686))
* **facade:** keep rate notes per request and the connection after access refusals (PTC-427, PTC-430) ([#381](https://github.com/newdave/plane-toolchain/issues/381)) ([6188d5d](https://github.com/newdave/plane-toolchain/commit/6188d5debbccabed35f7fe5f92fde1a257e8b736))
* **github:** evaluate the gate again when the title, base or draft state changes (PTC-415) ([#368](https://github.com/newdave/plane-toolchain/issues/368)) ([00511e8](https://github.com/newdave/plane-toolchain/commit/00511e816e1b3264a245bc40027e094ceeec49b1))
* **install:** keep user files when an installation is reverted (PTC-433) ([#377](https://github.com/newdave/plane-toolchain/issues/377)) ([08bcd3e](https://github.com/newdave/plane-toolchain/commit/08bcd3e64ab7516452ffb77758bf176aa49fe417))
* **install:** recognise the launcher and AGENTS.md block of every release (PTC-432) ([#376](https://github.com/newdave/plane-toolchain/issues/376)) ([149507d](https://github.com/newdave/plane-toolchain/commit/149507df024ad0ed8dde9332e6203e2c68bbf9c5))
* **install:** run the session hook for an installation in a subdirectory (PTC-436) ([#372](https://github.com/newdave/plane-toolchain/issues/372)) ([f82dcec](https://github.com/newdave/plane-toolchain/commit/f82dcecf69c53db6ef0e64e7171a2d0be45674e1))
* **install:** skip malformed local.env lines and refuse unreadable toolchain paths (PTC-425, PTC-437) ([#374](https://github.com/newdave/plane-toolchain/issues/374)) ([35d65d3](https://github.com/newdave/plane-toolchain/commit/35d65d320a2b3bec0ccc276f10f23b159d146d33))
* **markdown:** keep table pipes, literal markers and code languages when reading bodies (PTC-416) ([#370](https://github.com/newdave/plane-toolchain/issues/370)) ([b2a84ec](https://github.com/newdave/plane-toolchain/commit/b2a84ec36aaf5b18d92fa396ccd1147a37172021))
* read nested member rows and correct three write verb defects (PTC-409, PTC-423) ([#373](https://github.com/newdave/plane-toolchain/issues/373)) ([18c0f0c](https://github.com/newdave/plane-toolchain/commit/18c0f0c0c4857e00d32b178b3450ec84a2392a09))
* **release:** resolve the release tag the same way before and after publication (PTC-422) ([#385](https://github.com/newdave/plane-toolchain/issues/385)) ([b2f5576](https://github.com/newdave/plane-toolchain/commit/b2f5576ffadadc52c388deb1e577ffa66287f0b9))
* **release:** ship complete documentation and a Plane-only stdio archive (PTC-428, PTC-449) ([#395](https://github.com/newdave/plane-toolchain/issues/395)) ([431dc74](https://github.com/newdave/plane-toolchain/commit/431dc7456dc3e2192b6bbac894de46f151d23db0))
* **session:** refuse local settings a commit can control (PTC-431, PTC-419) ([#369](https://github.com/newdave/plane-toolchain/issues/369)) ([ee240a2](https://github.com/newdave/plane-toolchain/commit/ee240a272af39f0c83fcb334d2222f782a45ad08))
* settle lost writes by reading back and name unconfirmed raw fields (PTC-417, PTC-418) ([#371](https://github.com/newdave/plane-toolchain/issues/371)) ([7c41b40](https://github.com/newdave/plane-toolchain/commit/7c41b409c18259aa2d3e7c7f08da0d04a773b412))
* stop duplicate evidence comments and protect the benchmark ledger (PTC-420, PTC-421) ([#375](https://github.com/newdave/plane-toolchain/issues/375)) ([35b8d74](https://github.com/newdave/plane-toolchain/commit/35b8d74a8af32f1ef16ab1b5ea8baa9278b2e3b8))


### Changed

* decide every write outcome by one set of rules (PTC-441) ([#391](https://github.com/newdave/plane-toolchain/issues/391)) ([86d8776](https://github.com/newdave/plane-toolchain/commit/86d8776587c3e7b40782db38e6f0857228039522))
* enable the bugbear, simplify and pyupgrade rules in Ruff (PTC-446) ([#399](https://github.com/newdave/plane-toolchain/issues/399)) ([605fb28](https://github.com/newdave/plane-toolchain/commit/605fb28c148db58e8135b0d3b88bf193e25b09fb))
* **github:** separate eligibility, status and comments in the gate (PTC-442) ([#389](https://github.com/newdave/plane-toolchain/issues/389)) ([3e4f959](https://github.com/newdave/plane-toolchain/commit/3e4f9599250c171a91d55c3a7e00a5214e04a1c2))
* give each verb group its own handler module (PTC-439) ([#397](https://github.com/newdave/plane-toolchain/issues/397)) ([896471b](https://github.com/newdave/plane-toolchain/commit/896471b000ceab9aef70fb042ce93aa90f1e71d1))
* **install:** keep one Python copy of the version and worktree rules (PTC-444) ([#378](https://github.com/newdave/plane-toolchain/issues/378)) ([be8320e](https://github.com/newdave/plane-toolchain/commit/be8320efdb9198e0e7c2ab49f9116e1a5a9f6bb7))
* **install:** list the earlier AGENTS.md blocks in one table (PTC-445) ([#380](https://github.com/newdave/plane-toolchain/issues/380)) ([18d2346](https://github.com/newdave/plane-toolchain/commit/18d2346ab035193981340c4b9b73316f472a7124))
* **install:** share one atomic file writer (PTC-443) ([#382](https://github.com/newdave/plane-toolchain/issues/382)) ([30cb5c4](https://github.com/newdave/plane-toolchain/commit/30cb5c4cc72bd0b3511c33b69b18d453f592d123))
* move the shared errors and command helpers out of cli_commands (PTC-439) ([#396](https://github.com/newdave/plane-toolchain/issues/396)) ([21bb669](https://github.com/newdave/plane-toolchain/commit/21bb6693d66f88ae60f743a743a3a546304b571e))
* **skills:** keep shipped skills in the root skills folder (PTC-413) ([#365](https://github.com/newdave/plane-toolchain/issues/365)) ([bc0772c](https://github.com/newdave/plane-toolchain/commit/bc0772ccfc7347f7b398a5b5eb3a8c532d660699))


### Documentation

* correct small errors and test the hosted action lists (PTC-457) ([#383](https://github.com/newdave/plane-toolchain/issues/383)) ([7f50665](https://github.com/newdave/plane-toolchain/commit/7f5066551f1b9cc103803b5744002a179f658c9f))
* fill documentation gaps and give each fact one home (PTC-411) ([#363](https://github.com/newdave/plane-toolchain/issues/363)) ([1ecf710](https://github.com/newdave/plane-toolchain/commit/1ecf71031fae12dc935dbafc4e9ad582c077db0b))
* **skills:** state the origin of the GitHub workflow skill correctly (PTC-451) ([#387](https://github.com/newdave/plane-toolchain/issues/387)) ([82e48e3](https://github.com/newdave/plane-toolchain/commit/82e48e35f10b88727f05583cd92e8209c9b02a19))
* state each verb rule once and test the references (PTC-458) ([#388](https://github.com/newdave/plane-toolchain/issues/388)) ([a449cc8](https://github.com/newdave/plane-toolchain/commit/a449cc86cffa1f67de3d48c28dab18cc3c03f4bc))

## [0.29.0](https://github.com/newdave/plane-toolchain/compare/v0.28.0...v0.29.0) (2026-12-18)


### Added

* **archive:** add archived task and module reads and the unarchive verbs (PTC-401) ([#358](https://github.com/newdave/plane-toolchain/issues/358)) ([d608543](https://github.com/newdave/plane-toolchain/commit/d608543a2825bc87337573c0c35887161650aaa3))
* **task:** add the types, history and pql reads (PTC-403) ([#361](https://github.com/newdave/plane-toolchain/issues/361)) ([cfa9db5](https://github.com/newdave/plane-toolchain/commit/cfa9db51d3dbb4409686befddd95462a6ca05780))


### Fixed

* **install:** record the v0.28.0 config.md digests (PTC-407) ([#359](https://github.com/newdave/plane-toolchain/issues/359)) ([98f3f8c](https://github.com/newdave/plane-toolchain/commit/98f3f8c82acf0bf1c048f13de2dba5ed101783d3))

## [0.28.0](https://github.com/newdave/plane-toolchain/compare/v0.27.0...v0.28.0) (2026-12-18)


### Added

* **facade:** name the verb and list the actions when a tool lacks the action ([#354](https://github.com/newdave/plane-toolchain/issues/354)) ([47c2399](https://github.com/newdave/plane-toolchain/commit/47c2399238ef34b6f4e5be08f40a056450c7554b))
* **project:** add features and members read verbs ([#352](https://github.com/newdave/plane-toolchain/issues/352)) ([0a239cf](https://github.com/newdave/plane-toolchain/commit/0a239cfaae8e7a6e43bb779fa6d96d9a37f9286e))
* **project:** add list and show read verbs ([#353](https://github.com/newdave/plane-toolchain/issues/353)) ([955fdcf](https://github.com/newdave/plane-toolchain/commit/955fdcf9b558ae59a6870119117ef8fdd31ca5c0))


### Fixed

* **connection:** accept the hosted data envelope, offset paging and renamed fields (PTC-405) ([#356](https://github.com/newdave/plane-toolchain/issues/356)) ([8d25fb9](https://github.com/newdave/plane-toolchain/commit/8d25fb95ec5623b51930503768ee6c5936f55c8d))
* **connection:** alias the hosted id fields back to state, labels and assignees (PTC-406) ([#357](https://github.com/newdave/plane-toolchain/issues/357)) ([dcd0796](https://github.com/newdave/plane-toolchain/commit/dcd079649e1ff78fe836cd70cf547dddd8d4254f))

## [0.27.0](https://github.com/newdave/plane-toolchain/compare/v0.26.0...v0.27.0) (2026-12-17)


### Added

* **install:** trust the deployed toolchain's mise configuration during apply and update ([#346](https://github.com/newdave/plane-toolchain/issues/346)) ([123d210](https://github.com/newdave/plane-toolchain/commit/123d210c6f434ed6979affb2ca899e696297dcdb))
* **task:** add label_tasks verb to list the tasks that carry a label ([#351](https://github.com/newdave/plane-toolchain/issues/351)) ([85ba270](https://github.com/newdave/plane-toolchain/commit/85ba270d693427ec6fb7727dbf5383b08b6517a3))


### Fixed

* **deps:** update minor and patch updates ([#349](https://github.com/newdave/plane-toolchain/issues/349)) ([4317778](https://github.com/newdave/plane-toolchain/commit/431777864755fe567c7867bc576a20d066edff1c))


### Documentation

* **project:** record the live project archive proof and cover it with a test (PTC-396) ([#344](https://github.com/newdave/plane-toolchain/issues/344)) ([bf64227](https://github.com/newdave/plane-toolchain/commit/bf64227c8785335e68b82c569ca1d1486be5bcd4))
* write the full documentation set from the approved outline (PTC-397) ([#347](https://github.com/newdave/plane-toolchain/issues/347)) ([0c07ac5](https://github.com/newdave/plane-toolchain/commit/0c07ac55485b9ed05a557f2d5a834eeaff69842c))

## [0.26.0](https://github.com/newdave/plane-toolchain/compare/v0.25.0...v0.26.0) (2026-12-12)


### Added

* **comment:** add comment show and comment update verbs (PTC-393) ([#342](https://github.com/newdave/plane-toolchain/issues/342)) ([68e0170](https://github.com/newdave/plane-toolchain/commit/68e017009e2faed19b7cfd265464cf4c154c94bf))
* **project:** add a project tool with create, update, archive, unarchive, worklog_summary and update_features (PTC-392) ([#343](https://github.com/newdave/plane-toolchain/issues/343)) ([98996b6](https://github.com/newdave/plane-toolchain/commit/98996b6b79d0827b8a5b6425bad6d59a8d7d114b))
* **task:** add state_show and label_show verbs to the facade and CLI (PTC-394) ([#340](https://github.com/newdave/plane-toolchain/issues/340)) ([3585ab2](https://github.com/newdave/plane-toolchain/commit/3585ab2888c11eea44ac8eb812bb1df3b77119e2))

## [0.25.0](https://github.com/newdave/plane-toolchain/compare/v0.24.0...v0.25.0) (2026-12-12)


### Added

* **comment:** return lean comment list rows of id, comment, created_at and author (PTC-384) ([#336](https://github.com/newdave/plane-toolchain/issues/336)) ([b0863cf](https://github.com/newdave/plane-toolchain/commit/b0863cf5140ff3a0b05742500682f02d15a66f22))
* **facade:** name only actions in the tool listing and serve arguments through a help action (PTC-388) ([#335](https://github.com/newdave/plane-toolchain/issues/335)) ([c279919](https://github.com/newdave/plane-toolchain/commit/c279919de84bb0223bf05dd5c71b485f9fbb4f7c))
* **facade:** verify every write from its response and read only when it cannot prove it (PTC-383) ([#337](https://github.com/newdave/plane-toolchain/issues/337)) ([08b3afe](https://github.com/newdave/plane-toolchain/commit/08b3afe6a90dad6c243e15c54df39d03488c5705))
* **reads:** return paged lists as results, total_count and next_cursor only (PTC-385) ([#338](https://github.com/newdave/plane-toolchain/issues/338)) ([04d4b0d](https://github.com/newdave/plane-toolchain/commit/04d4b0db4c8871a27d31d87096edaf36886fc720))
* **skill:** cut the plane-tasks text read before the first Plane call to 6,000 bytes (PTC-387) ([#339](https://github.com/newdave/plane-toolchain/issues/339)) ([e59426b](https://github.com/newdave/plane-toolchain/commit/e59426bfa677d84ea85a9b08a0b6fa3047b4fb7e))
* **verbs:** accept a list for fields and a true or false string for done (PTC-386) ([#334](https://github.com/newdave/plane-toolchain/issues/334)) ([a4d0507](https://github.com/newdave/plane-toolchain/commit/a4d0507bd296133762d2760f703372b9bcedc409))


### Fixed

* **markdown:** support italics, keep links, and name the Page body body (PTC-390) ([#333](https://github.com/newdave/plane-toolchain/issues/333)) ([05f114e](https://github.com/newdave/plane-toolchain/commit/05f114e03d01e0ef1c24ea20e4816d618c00d803))


### Documentation

* **readme:** refresh the tool listing figure from a plane measure run at fbe74d1 (PTC-389) ([#331](https://github.com/newdave/plane-toolchain/issues/331)) ([d974428](https://github.com/newdave/plane-toolchain/commit/d9744284706b9966e1331b30986297de59e68bdd))

## [0.24.0](https://github.com/newdave/plane-toolchain/compare/v0.23.0...v0.24.0) (2026-12-12)


### Added

* **comment:** add a comment delete verb behind an explicit destructive flag (PTC-371) ([#320](https://github.com/newdave/plane-toolchain/issues/320)) ([e38253f](https://github.com/newdave/plane-toolchain/commit/e38253fe17304ebc4659b1242e9bc93ecad6afb0))
* **intake:** add an intake delete verb behind the owner switch and an explicit destructive flag (PTC-374) ([#321](https://github.com/newdave/plane-toolchain/issues/321)) ([51dc0fa](https://github.com/newdave/plane-toolchain/commit/51dc0fa666e727127e675fc84f3eb0759bdb9acd))
* **measure:** record the release version, command line and options in benchmark run files and reports (PTC-380) ([#330](https://github.com/newdave/plane-toolchain/issues/330)) ([68bc40b](https://github.com/newdave/plane-toolchain/commit/68bc40bc20c1b1de57de5b6106cc65239370d5f7))
* **module:** add module archive and delete verbs behind an explicit destructive flag (PTC-373) ([#323](https://github.com/newdave/plane-toolchain/issues/323)) ([d3e4539](https://github.com/newdave/plane-toolchain/commit/d3e45399ec4e439b4d09c5ee826e3c975dceb825))
* **page:** add Page archive, delete and unlink verbs behind an explicit destructive flag (PTC-372) ([#322](https://github.com/newdave/plane-toolchain/issues/322)) ([c05ed7d](https://github.com/newdave/plane-toolchain/commit/c05ed7d29d7a7ff3fc7cf25e354b592d1abecb5f))
* **relation:** add a relation delete verb behind an explicit destructive flag (PTC-370) ([#319](https://github.com/newdave/plane-toolchain/issues/319)) ([05c4ac9](https://github.com/newdave/plane-toolchain/commit/05c4ac9a492773e474e784da0af9585beed488e5))
* **task:** add state and label delete verbs behind the owner switch and an explicit destructive flag (PTC-376) ([#325](https://github.com/newdave/plane-toolchain/issues/325)) ([2f01a61](https://github.com/newdave/plane-toolchain/commit/2f01a61b1259ac6439ff76c223fe8a2a068caf29))
* **task:** add task archive and delete verbs behind an explicit destructive flag (PTC-375) ([#324](https://github.com/newdave/plane-toolchain/issues/324)) ([49d1c0a](https://github.com/newdave/plane-toolchain/commit/49d1c0a338ebd2e18cb50a22afa21ad5c3dbbcaf))


### Fixed

* **markdown:** convert a body wrapped in a single outer div instead of preserving HTML (PTC-378) ([#327](https://github.com/newdave/plane-toolchain/issues/327)) ([a06ffa6](https://github.com/newdave/plane-toolchain/commit/a06ffa6bfa878ecc0c9e8d1aed847455fcc10e34))


### Changed

* **launcher:** split plane.sh into a dispatcher and sourced helpers (PTC-377) ([#329](https://github.com/newdave/plane-toolchain/issues/329)) ([e469a0d](https://github.com/newdave/plane-toolchain/commit/e469a0de1578e6887e280a87a17fd06fe4767d5a))


### Documentation

* **measure:** document the benchmark method for independent verification (PTC-368) ([#316](https://github.com/newdave/plane-toolchain/issues/316)) ([d44846e](https://github.com/newdave/plane-toolchain/commit/d44846e18d23327c1523a954c634ee5ab1f0de1b))
* **page:** record that an archived Page stays retrievable and a deleted one answers 404, as confirmed live (PTC-381) ([#328](https://github.com/newdave/plane-toolchain/issues/328)) ([fe58889](https://github.com/newdave/plane-toolchain/commit/fe588891833edb05f62c4a388fd4bf9dee02fa85))
* **skill:** guide agents to batch independent facade calls and skip redundant reads (PTC-364) ([#317](https://github.com/newdave/plane-toolchain/issues/317)) ([f6f8b97](https://github.com/newdave/plane-toolchain/commit/f6f8b97e0178803b3e11639f041a663be239f715))
* **task:** state that an archived task's identifier answers 404, as confirmed live ([#326](https://github.com/newdave/plane-toolchain/issues/326)) ([0798fe8](https://github.com/newdave/plane-toolchain/commit/0798fe86c56e213f3c9a7a3c288297bd0cd88d4c))

## [0.23.0](https://github.com/newdave/plane-toolchain/compare/v0.22.0...v0.23.0) (2026-12-12)


### Added

* **dev:** add git:land-pr to land a branch through its pull request ([#311](https://github.com/newdave/plane-toolchain/issues/311)) ([27dd8e3](https://github.com/newdave/plane-toolchain/commit/27dd8e3a35bf3ee555c9412b3749bff6020e837e))
* **dev:** run only the tests a local change needs in mise run check ([#314](https://github.com/newdave/plane-toolchain/issues/314)) ([0a0e9c9](https://github.com/newdave/plane-toolchain/commit/0a0e9c9605a5f587815c7536e06eb21a5ee54c48))
* **facade:** settle uncertain state, label, assignee and parent writes by reading them back (PTC-362) ([#307](https://github.com/newdave/plane-toolchain/issues/307)) ([cefc340](https://github.com/newdave/plane-toolchain/commit/cefc340c044edd2e90c0a4e02163aafe5038bf46))
* **install:** carry the merged-work-is-Done rule into installed projects (PTC-367) ([#312](https://github.com/newdave/plane-toolchain/issues/312)) ([64e0ff7](https://github.com/newdave/plane-toolchain/commit/64e0ff79ce4af1d102aeef9e0f5c831dc866f6f8))
* **lifecycle:** mark merged work Done and hand delivery to a release task (PTC-367) ([#304](https://github.com/newdave/plane-toolchain/issues/304)) ([9885d2b](https://github.com/newdave/plane-toolchain/commit/9885d2bed3284c9f7a0b503abc062949c83c2183))
* **lifecycle:** post an optional evidence comment with finish, start and unblock (PTC-358) ([#309](https://github.com/newdave/plane-toolchain/issues/309)) ([db7e2ec](https://github.com/newdave/plane-toolchain/commit/db7e2eced608e3d81bafb2adc6fd4dddb52d84b6))
* **measure:** add workflow scenarios and prompt-cache turn pricing (PTC-365) ([#306](https://github.com/newdave/plane-toolchain/issues/306)) ([b65e93b](https://github.com/newdave/plane-toolchain/commit/b65e93b4d48119905c1fca0dbd3757204b6162da))
* **page:** attach a new Page to a task in page create (PTC-361) ([#305](https://github.com/newdave/plane-toolchain/issues/305)) ([1013b7a](https://github.com/newdave/plane-toolchain/commit/1013b7ac4ec8399b90de07b58c5e5831db1c8431))
* **task:** read several tasks in one task show call (PTC-363) ([#303](https://github.com/newdave/plane-toolchain/issues/303)) ([827af7c](https://github.com/newdave/plane-toolchain/commit/827af7c227a4c69dd596e2dc637e885dfead5076))
* **task:** set state, labels, assignees and start in task create (PTC-360) ([#302](https://github.com/newdave/plane-toolchain/issues/302)) ([bf39ab2](https://github.com/newdave/plane-toolchain/commit/bf39ab262e6575aa9e4c581e9e0528e3dca1785f))


### Fixed

* **dev:** retry git:land-pr when main moves while CI runs ([#313](https://github.com/newdave/plane-toolchain/issues/313)) ([7ddbb9c](https://github.com/newdave/plane-toolchain/commit/7ddbb9c216fcc73d6460cc44eb1207bae407cf72))


### Documentation

* explain the Plane Cloud facade and its measured benefits ([#308](https://github.com/newdave/plane-toolchain/issues/308)) ([a25a9ac](https://github.com/newdave/plane-toolchain/commit/a25a9ac1a917a6ed769aaef100db77371aa9f34d))
* **readme:** restore write settling, Decision 0009 and the evidence comment; move the land-pr note ([#315](https://github.com/newdave/plane-toolchain/issues/315)) ([14eb012](https://github.com/newdave/plane-toolchain/commit/14eb012bbd16a8d977ac5b091b5b07454b224b23))

## [0.22.0](https://github.com/newdave/plane-toolchain/compare/v0.21.1...v0.22.0) (2026-12-12)


### Added

* **lifecycle:** return the stored fields each lifecycle verb verified (PTC-357) ([#301](https://github.com/newdave/plane-toolchain/issues/301)) ([7841149](https://github.com/newdave/plane-toolchain/commit/7841149aacf9f5d8b77a2abb07131f85be1ba697))
* **skill:** split plane-tasks into section files and cover the current facade (PTC-356) ([#298](https://github.com/newdave/plane-toolchain/issues/298)) ([8a9a4de](https://github.com/newdave/plane-toolchain/commit/8a9a4deb0ad2643a363babfc07ce146d2099bea2))
* **task:** combine field, label, assignee and parent changes in one task update (PTC-359) ([#300](https://github.com/newdave/plane-toolchain/issues/300)) ([713f219](https://github.com/newdave/plane-toolchain/commit/713f219b9ce1a489de4468f1f316b4c0b16a91e7))

## [0.21.1](https://github.com/newdave/plane-toolchain/compare/v0.21.0...v0.21.1) (2026-12-11)


### Fixed

* **measure:** use a label other than awaiting-decision in the label_name scenarios (PTC-281) ([#296](https://github.com/newdave/plane-toolchain/issues/296)) ([ba92c84](https://github.com/newdave/plane-toolchain/commit/ba92c843fcccbab7a1a48f51721666a2a72f7509))

## [0.21.0](https://github.com/newdave/plane-toolchain/compare/v0.20.0...v0.21.0) (2026-12-11)


### Added

* **measure:** benchmark the newer facade verbs cold and warm and recount raw usage (PTC-281) ([#291](https://github.com/newdave/plane-toolchain/issues/291)) ([a9a3c32](https://github.com/newdave/plane-toolchain/commit/a9a3c32c69dee4c2e85aaf25842460199b67a5c5))

## [0.20.0](https://github.com/newdave/plane-toolchain/compare/v0.19.0...v0.20.0) (2026-12-11)


### Added

* **facade:** add owner-gated state and label writes (PTC-311) ([#294](https://github.com/newdave/plane-toolchain/issues/294)) ([760f19d](https://github.com/newdave/plane-toolchain/commit/760f19df788a1569ff579af7bfd9288a4c60c0ed))
* **facade:** add the intake tool with owner-gated triage verbs (PTC-310) ([#293](https://github.com/newdave/plane-toolchain/issues/293)) ([06e2a37](https://github.com/newdave/plane-toolchain/commit/06e2a3757d8f0c921439085a72673a4b42fc9a0c))


### Fixed

* **raw:** default project_id to the configured project where the action documents it (PTC-313) ([#290](https://github.com/newdave/plane-toolchain/issues/290)) ([d2d43e3](https://github.com/newdave/plane-toolchain/commit/d2d43e32c7c06892ee25c53438d041d2218fc21f))

## [0.19.0](https://github.com/newdave/plane-toolchain/compare/v0.18.0...v0.19.0) (2026-12-11)


### Added

* **facade:** let task create and update set and clear the parent task (PTC-276) ([#288](https://github.com/newdave/plane-toolchain/issues/288)) ([1a5db5f](https://github.com/newdave/plane-toolchain/commit/1a5db5f2932bbe1fbd40ecd5fe8c082efb11f8e1))

## [0.18.0](https://github.com/newdave/plane-toolchain/compare/v0.17.0...v0.18.0) (2026-12-11)


### Added

* **facade:** add assignee writes and a current-member read (PTC-279) ([#285](https://github.com/newdave/plane-toolchain/issues/285)) ([6e1aca8](https://github.com/newdave/plane-toolchain/commit/6e1aca8271e6ab72a4a4881d81f0140f139f3bb7))
* **facade:** add read verbs for search, module tasks, projects, members, labels and states (PTC-274) ([#286](https://github.com/newdave/plane-toolchain/issues/286)) ([97e33c7](https://github.com/newdave/plane-toolchain/commit/97e33c7e4e88067f5d761e8b0564f6e8579fde75))

## [0.17.0](https://github.com/newdave/plane-toolchain/compare/v0.16.0...v0.17.0) (2026-12-11)


### Added

* **facade:** add page attached verb listing a task's Pages (PTC-280) ([#280](https://github.com/newdave/plane-toolchain/issues/280)) ([f805b38](https://github.com/newdave/plane-toolchain/commit/f805b383cb00a087be89fb4b69eff3a174ac9fdb))
* **measure:** add a repeatable write benchmark for facade and direct access (PTC-264) ([#283](https://github.com/newdave/plane-toolchain/issues/283)) ([9d74928](https://github.com/newdave/plane-toolchain/commit/9d749282eb85530339127ecaf2a2eda9251a7e44))


### Fixed

* **facade:** start under the previous release's shim before update runs (PTC-323) ([#284](https://github.com/newdave/plane-toolchain/issues/284)) ([b6d77a7](https://github.com/newdave/plane-toolchain/commit/b6d77a7579f5e0b019cd15c3d504cc38e9011193))

## [0.16.0](https://github.com/newdave/plane-toolchain/compare/v0.15.0...v0.16.0) (2026-12-11)


### Added

* **facade:** add label writes by name to task update (PTC-278) ([#279](https://github.com/newdave/plane-toolchain/issues/279)) ([b383c9e](https://github.com/newdave/plane-toolchain/commit/b383c9ed8854cb180eb1361bdd5f17136c080259))
* **facade:** convert every HTML body to and from Markdown, including raw (PTC-286) ([#263](https://github.com/newdave/plane-toolchain/issues/263)) ([5b4ece5](https://github.com/newdave/plane-toolchain/commit/5b4ece5a6eef7a49c224b3bf2230f32abdd5a84b))
* **facade:** require PLANE_PROJECT in the facade's environment (PTC-304) ([#264](https://github.com/newdave/plane-toolchain/issues/264)) ([7d4df90](https://github.com/newdave/plane-toolchain/commit/7d4df90ad363fe39eceb8a43b7c1591d42608105))
* **facade:** resolve state and label names through one shared resolver (PTC-277) ([#277](https://github.com/newdave/plane-toolchain/issues/277)) ([34c0b05](https://github.com/newdave/plane-toolchain/commit/34c0b05e78ea3393f3a7fdbecda684d24517c3e7))
* **repair:** catch whitespace-only bodies and add bulk repair (PTC-307) ([#266](https://github.com/newdave/plane-toolchain/issues/266)) ([b6e6fcc](https://github.com/newdave/plane-toolchain/commit/b6e6fcc76202e002a1c2682dbef69da593956d91))


### Fixed

* **ci:** fail on a failed check selection and test changelog changes (PTC-289) ([#269](https://github.com/newdave/plane-toolchain/issues/269)) ([bb0dba3](https://github.com/newdave/plane-toolchain/commit/bb0dba3c4de39b6a0857dce4a1066141bef422f1))
* **connection:** confirm deletes that Plane answers with 403 after a prior read (PTC-312) ([#275](https://github.com/newdave/plane-toolchain/issues/275)) ([f378376](https://github.com/newdave/plane-toolchain/commit/f3783769ccba51ce0cb68655c7992db9c75f030a))
* **install:** emit one actionable warning per legacy installer entry (PTC-291) ([#274](https://github.com/newdave/plane-toolchain/issues/274)) ([d095c00](https://github.com/newdave/plane-toolchain/commit/d095c00c9699862d968dcd1a8104a78124682a81))
* **markdown:** preserve meaningful table spans in write readback (PTC-290) ([#271](https://github.com/newdave/plane-toolchain/issues/271)) ([87badbb](https://github.com/newdave/plane-toolchain/commit/87badbb2cf8cf271eba5017c4b586b6a98adee4e))
* **page:** verify the complete body returned by Page creation (PTC-296) ([#267](https://github.com/newdave/plane-toolchain/issues/267)) ([c4661b8](https://github.com/newdave/plane-toolchain/commit/c4661b8fd6d5c78fd55cbe97e96552046afcbb4e))
* **raw:** guard null clears, transfers, role changes and set_value (PTC-282) ([#273](https://github.com/newdave/plane-toolchain/issues/273)) ([dfb10cc](https://github.com/newdave/plane-toolchain/commit/dfb10ccd3deed67a25b883f5c1943ed390b7f54a))
* **release:** verify the release tag before publishing archives (PTC-295) ([#272](https://github.com/newdave/plane-toolchain/issues/272)) ([0a31296](https://github.com/newdave/plane-toolchain/commit/0a312966ca1a783760c972a44e7e49afdef2553b))


### Performance

* **github:** resolve Plane references by identifier instead of scanning the project (PTC-294) ([#278](https://github.com/newdave/plane-toolchain/issues/278)) ([1a72a40](https://github.com/newdave/plane-toolchain/commit/1a72a40d30ef2f5ba3bfa16428e8957040ef7a94))
* **markdown:** reuse one parsed document during HTML-to-Markdown conversion (PTC-292) ([#276](https://github.com/newdave/plane-toolchain/issues/276)) ([40955bf](https://github.com/newdave/plane-toolchain/commit/40955bf08f7fd2c52ca0b1d75b49b9ec1917a901))

## [0.15.0](https://github.com/newdave/plane-toolchain/compare/v0.14.0...v0.15.0) (2026-12-11)


### ⚠ BREAKING CHANGES

* task create and task update no longer accept --external-id or --external-source, and the facade task verbs no longer accept external_id or external_source.

### Added

* **connection:** keep a shared local rate budget and wait before Plane refuses (PTC-266) ([#260](https://github.com/newdave/plane-toolchain/issues/260)) ([a27dfc3](https://github.com/newdave/plane-toolchain/commit/a27dfc3c4106c065cbf78dd5e1124a06b24b9d02))
* **facade:** trim remaining large passthrough responses (PTC-270) ([#256](https://github.com/newdave/plane-toolchain/issues/256)) ([90387a3](https://github.com/newdave/plane-toolchain/commit/90387a3ee24480c7f8e064c74653255c45db08d7))
* remove external-ID task options and resolve PR gate references by Plane identifier (PTC-288) ([#259](https://github.com/newdave/plane-toolchain/issues/259)) ([0b11502](https://github.com/newdave/plane-toolchain/commit/0b11502eef92cd31a80ab4a2a1e4ec038990ee74))


### Fixed

* **connection:** accept empty delete results and classify definite 4xx refusals (PTC-268) ([#251](https://github.com/newdave/plane-toolchain/issues/251)) ([8bf9060](https://github.com/newdave/plane-toolchain/commit/8bf9060d546b0c8412539f964fffd521ee1857f4))
* **contract:** check hosted contract per action and at facade startup (PTC-284) ([#262](https://github.com/newdave/plane-toolchain/issues/262)) ([ee0531e](https://github.com/newdave/plane-toolchain/commit/ee0531e5133414a3b31a4457cc341c0584b38f93))
* **facade:** guard raw removal arguments, detach actions and list replacement (PTC-269) ([#253](https://github.com/newdave/plane-toolchain/issues/253)) ([bc48f83](https://github.com/newdave/plane-toolchain/commit/bc48f83f8d7526abb5f1934832ba3ea6caedcf60))
* **facade:** refuse a misconfigured module start and name the cause of a cancelled worker (PTC-287) ([#261](https://github.com/newdave/plane-toolchain/issues/261)) ([24a9bdd](https://github.com/newdave/plane-toolchain/commit/24a9bddcdf3b36c4c31d429f5fb13cce45314925))
* **lifecycle:** verify every changed field after a write (PTC-283) ([#258](https://github.com/newdave/plane-toolchain/issues/258)) ([9c93a44](https://github.com/newdave/plane-toolchain/commit/9c93a44efdd9807473b4addfe43b70b5bd0e0da6))
* **markdown:** accept Plane's stored tables and inline marks in page readback (PTC-267) ([#254](https://github.com/newdave/plane-toolchain/issues/254)) ([57292a3](https://github.com/newdave/plane-toolchain/commit/57292a312a1622f4524ba3ddddf782e70b5817d8))
* stop suggesting external_id in agent guidance and defaults (PTC-272) ([#250](https://github.com/newdave/plane-toolchain/issues/250)) ([86f7141](https://github.com/newdave/plane-toolchain/commit/86f71412630619810fefdc8100590f1812e9f44e))

## [0.14.0](https://github.com/newdave/plane-toolchain/compare/v0.13.2...v0.14.0) (2026-12-11)


### Added

* **facade:** return lean results and compact JSON (PTC-262) ([#247](https://github.com/newdave/plane-toolchain/issues/247)) ([517c184](https://github.com/newdave/plane-toolchain/commit/517c184fccac9927e1dbc11d420ad26b9fc2cedf))


### Fixed

* **facade:** confirm module update by one retrieve when the response lacks an id (PTC-261) ([#249](https://github.com/newdave/plane-toolchain/issues/249)) ([a7b53ba](https://github.com/newdave/plane-toolchain/commit/a7b53ba22f61c6e72eb2676f397787bf4952ad06))


### Documentation

* **skill:** add economy rules for clients without the facade (PTC-263) ([#246](https://github.com/newdave/plane-toolchain/issues/246)) ([5152f29](https://github.com/newdave/plane-toolchain/commit/5152f29825636e48c3e1d11b148757df5b7c6c54))

## [0.13.2](https://github.com/newdave/plane-toolchain/compare/v0.13.1...v0.13.2) (2026-12-11)


### Fixed

* **facade:** report Plane rate limits with their wait (PTC-252) ([#244](https://github.com/newdave/plane-toolchain/issues/244)) ([caf42f9](https://github.com/newdave/plane-toolchain/commit/caf42f99a4f991e36b27a996e14be0f6a0e208d9))

## [0.13.1](https://github.com/newdave/plane-toolchain/compare/v0.13.0...v0.13.1) (2026-12-11)


### Fixed

* **markdown:** send compact HTML so Plane's editor adds no empty bullets (PTC-248) ([#242](https://github.com/newdave/plane-toolchain/issues/242)) ([f9273ef](https://github.com/newdave/plane-toolchain/commit/f9273efe2fdf4ed070d7ae2b949ca18ed8b5d54f))

## [0.13.0](https://github.com/newdave/plane-toolchain/compare/v0.12.1...v0.13.0) (2026-12-11)


### Added

* **facade:** add module verbs to the CLI and facade (PTC-249) ([#239](https://github.com/newdave/plane-toolchain/issues/239)) ([3ba513b](https://github.com/newdave/plane-toolchain/commit/3ba513bb412a51e36d04f9f78340d3ed8c13bf05))
* **install:** install GitHub Actions workflow examples by default, add --force ([#234](https://github.com/newdave/plane-toolchain/issues/234)) ([68eeee8](https://github.com/newdave/plane-toolchain/commit/68eeee85293fa309e15ad858e12dfc4e7485d6c9))


### Documentation

* **agents:** drop the caveman example from the documentation rule ([c4dc029](https://github.com/newdave/plane-toolchain/commit/c4dc0293a3e0b3001debf14d54af08bfaf528d86))
* **agents:** explain tokenade-wrapped Bash commands to the auto-mode classifier ([#237](https://github.com/newdave/plane-toolchain/issues/237)) ([ee5e741](https://github.com/newdave/plane-toolchain/commit/ee5e74125da31c5518041887c5c406d0a94b244e))

## [0.12.1](https://github.com/newdave/plane-toolchain/compare/v0.12.0...v0.12.1) (2026-12-09)


### Fixed

* **github:** refuse the maintenance exemption for draft and closed pull requests (PTC-223) ([#235](https://github.com/newdave/plane-toolchain/issues/235)) ([146b590](https://github.com/newdave/plane-toolchain/commit/146b590eb143eeedadb47108dcf37822cac4bb2f))

## [0.12.0](https://github.com/newdave/plane-toolchain/compare/v0.11.0...v0.12.0) (2026-12-08)


### Added

* **github:** record pushed commits on Plane tasks ([#233](https://github.com/newdave/plane-toolchain/issues/233)) ([3e47731](https://github.com/newdave/plane-toolchain/commit/3e477318cb5161717c2c4b4b297977e50aaf15ff))
* **install:** deploy the toolchain to the user data directory and let the shim find it (PTC-247) ([#232](https://github.com/newdave/plane-toolchain/issues/232)) ([a9abd5b](https://github.com/newdave/plane-toolchain/commit/a9abd5b14c04bd0f9df98cdbb1dde462d1bc2a81))


### Fixed

* **config:** keep revert from deleting a rotated PLANE_API_KEY secret (PTC-224) ([#222](https://github.com/newdave/plane-toolchain/issues/222)) ([c107f30](https://github.com/newdave/plane-toolchain/commit/c107f30a0871096474afef9e0dab5e80527826b7))
* **config:** print a clear error when enable or disable is refused (PTC-237) ([#223](https://github.com/newdave/plane-toolchain/issues/223)) ([89fd710](https://github.com/newdave/plane-toolchain/commit/89fd7109d1c332308d66234085b6436eb6ee1335))
* **connection:** classify hosted rate-limit and server errors so evidence reads retry (PTC-244) ([#219](https://github.com/newdave/plane-toolchain/issues/219)) ([5369ada](https://github.com/newdave/plane-toolchain/commit/5369ada139963c63eafa95c2c4e4a0f311edcf83))
* **errors:** keep user text out of ToolError and check the tool name in the destructive guard (PTC-239) ([#213](https://github.com/newdave/plane-toolchain/issues/213)) ([2262e46](https://github.com/newdave/plane-toolchain/commit/2262e4643786ff42c3482adac27ef703e8b38c0d))
* **facade:** keep the connection on settled refusals and read the environment once per request (PTC-238) ([#221](https://github.com/newdave/plane-toolchain/issues/221)) ([5dfbaf2](https://github.com/newdave/plane-toolchain/commit/5dfbaf21c63f41541cbc8c717eb446120825d22a))
* **github:** report the configured reference bounds in the gate error (PTC-230) ([#228](https://github.com/newdave/plane-toolchain/issues/228)) ([3055408](https://github.com/newdave/plane-toolchain/commit/3055408d3e26f3a4466da3e6e7d6493a6212efe0))
* **github:** validate GITHUB_API_URL before the gate sends the token (PTC-228) ([#225](https://github.com/newdave/plane-toolchain/issues/225)) ([7fa71a4](https://github.com/newdave/plane-toolchain/commit/7fa71a44394822e292c4c4d70aacc3a7c7f032a8))
* **install:** create the awaiting-decision label through the hosted MCP connection (PTC-232) ([#214](https://github.com/newdave/plane-toolchain/issues/214)) ([b4376a2](https://github.com/newdave/plane-toolchain/commit/b4376a28922e431034c914cb53d5354efbf0370e))
* **install:** repoint PLANE_TOOLCHAIN to the new release when update runs (PTC-234) ([#218](https://github.com/newdave/plane-toolchain/issues/218)) ([cb4037e](https://github.com/newdave/plane-toolchain/commit/cb4037e81abf16505189bd6564f84a7b8c32d223))
* **install:** share one env-file normaliser across session, installer and shim (PTC-243) ([#226](https://github.com/newdave/plane-toolchain/issues/226)) ([e787652](https://github.com/newdave/plane-toolchain/commit/e787652f82ed41374ae019a1a1ac362e8cafe99b))
* remove dead code and fix small CLI inconsistencies (PTC-242) ([#229](https://github.com/newdave/plane-toolchain/issues/229)) ([1760720](https://github.com/newdave/plane-toolchain/commit/1760720fc0456dc774b7827bba4be601c7ac60f0))
* **shim:** fail clearly on an old system python3 (PTC-233) ([#215](https://github.com/newdave/plane-toolchain/issues/215)) ([f46a136](https://github.com/newdave/plane-toolchain/commit/f46a1364bb2764259c772539ebfe88f943c14467))
* **shim:** fail clearly on an old system python3 (PTC-233) ([#215](https://github.com/newdave/plane-toolchain/issues/215)) ([#220](https://github.com/newdave/plane-toolchain/issues/220)) ([26b3665](https://github.com/newdave/plane-toolchain/commit/26b36653cd61cafbf55e5536d32140b25580ddaf))
* **write:** refuse page patch and task section edits over a concurrent change (PTC-227) ([#217](https://github.com/newdave/plane-toolchain/issues/217)) ([c2ca277](https://github.com/newdave/plane-toolchain/commit/c2ca2777ba34104b5aa675ac73296b55499b2c34))


### Performance

* **facade:** make the hosted pacing interval injectable for the stdio tests (PTC-241) ([#227](https://github.com/newdave/plane-toolchain/issues/227)) ([5142d22](https://github.com/newdave/plane-toolchain/commit/5142d22d3dd93012fef04259bae8b8973b7b539a))


### Changed

* **install:** split the installer into a package behind a thin entry script (PTC-246) ([#230](https://github.com/newdave/plane-toolchain/issues/230)) ([2f0c2c0](https://github.com/newdave/plane-toolchain/commit/2f0c2c01ac771ee6b50250ec46d51646c595b1a1))


### Documentation

* **config:** document the intentional endpoint difference between the CLI and the facade (PTC-240) ([#224](https://github.com/newdave/plane-toolchain/issues/224)) ([ecd24e5](https://github.com/newdave/plane-toolchain/commit/ecd24e5445f519953201e55479578b499836422b))
* **install:** list doctor and skills in the shim command table (PTC-245) ([#231](https://github.com/newdave/plane-toolchain/issues/231)) ([aab0d65](https://github.com/newdave/plane-toolchain/commit/aab0d651d03b34b595d469af64bfb484afe5b1c6))

## [0.11.0](https://github.com/newdave/plane-toolchain/compare/v0.10.0...v0.11.0) (2026-12-08)


### ⚠ BREAKING CHANGES

* **install:** a toolchain placed inside a project, including at .plane/toolchain, no longer runs; deploy plane-toolchain outside it.

### Added

* **install:** search the usual plane-toolchain locations in the shim (PTC-231) ([#206](https://github.com/newdave/plane-toolchain/issues/206)) ([fae8a25](https://github.com/newdave/plane-toolchain/commit/fae8a25066bb7ab5020d68dd54806caf737a19e1))
* register the Plane facade for Antigravity in this checkout ([#211](https://github.com/newdave/plane-toolchain/issues/211)) ([d969301](https://github.com/newdave/plane-toolchain/commit/d969301ba7070aa42d3308b6a234d84126058412))


### Fixed

* **connection:** refuse redirects explicitly in the hosted MCP client (PTC-229) ([#210](https://github.com/newdave/plane-toolchain/issues/210)) ([473e980](https://github.com/newdave/plane-toolchain/commit/473e9804dbc5147a80c41628b3d6c640b8826892))
* **facade:** keep raw in the configured project and gate destructive actions (PTC-226) ([#209](https://github.com/newdave/plane-toolchain/issues/209)) ([adc59f4](https://github.com/newdave/plane-toolchain/commit/adc59f47ba18baea00de62d623f100656eb2b899))
* **install:** finish an interrupted update by running update again (PTC-222) ([#207](https://github.com/newdave/plane-toolchain/issues/207)) ([4d2c4f0](https://github.com/newdave/plane-toolchain/commit/4d2c4f0612c0fb497a0e8398c7323fc46d7e8d2a))
* **install:** keep the age key variables out of the toolchain process (PTC-225) ([#208](https://github.com/newdave/plane-toolchain/issues/208)) ([3766705](https://github.com/newdave/plane-toolchain/commit/3766705a273b9b9b0acc80a8c9608b5ffd969373))
* **install:** refuse a plane-toolchain inside the project (PTC-221) ([#204](https://github.com/newdave/plane-toolchain/issues/204)) ([089162e](https://github.com/newdave/plane-toolchain/commit/089162e4fa33f7b5f3e340f304f745af19301b60))

## [0.10.0](https://github.com/newdave/plane-toolchain/compare/v0.9.1...v0.10.0) (2026-12-07)


### Added

* **install:** add doctor and skills subcommands to the project shim (PTC-217, PTC-218) ([#201](https://github.com/newdave/plane-toolchain/issues/201)) ([d32dc37](https://github.com/newdave/plane-toolchain/commit/d32dc377e2421c3c65f2c5b0da6c41134ffcaf06))
* **install:** store the toolchain location relative to the project (PTC-220) ([#203](https://github.com/newdave/plane-toolchain/issues/203)) ([d8342c3](https://github.com/newdave/plane-toolchain/commit/d8342c3a3da20aa015748057c16d19dcd93115cc))

## [0.9.1](https://github.com/newdave/plane-toolchain/compare/v0.9.0...v0.9.1) (2026-12-07)


### Documentation

* add a guide table, a first-read walkthrough and a facade read example (PTC-217) ([#199](https://github.com/newdave/plane-toolchain/issues/199)) ([1adfa03](https://github.com/newdave/plane-toolchain/commit/1adfa038ff6884ac0162e854e3f9eacd556bbb47))

## [0.9.0](https://github.com/newdave/plane-toolchain/compare/v0.8.1...v0.9.0) (2026-12-07)


### Added

* **mcp:** register CodeGraph and pre-approve this repository's servers (PTC-215) ([#198](https://github.com/newdave/plane-toolchain/issues/198)) ([21e18c9](https://github.com/newdave/plane-toolchain/commit/21e18c9af3c6872b78b5443dc86d6e4ff14c2c49))


### Documentation

* make CodeGraph part of the project (PTC-215) ([#195](https://github.com/newdave/plane-toolchain/issues/195)) ([f86dcb2](https://github.com/newdave/plane-toolchain/commit/f86dcb20f50969d8c0f4c42b89cd006f5d240310))

## [0.8.1](https://github.com/newdave/plane-toolchain/compare/v0.8.0...v0.8.1) (2026-12-07)


### Fixed

* **mcp:** load the Plane key for this repository's own MCP server (PTC-214) ([#193](https://github.com/newdave/plane-toolchain/issues/193)) ([8cdb1a2](https://github.com/newdave/plane-toolchain/commit/8cdb1a2b9eb386ae5c7286fd47ec7e1ce5cca76b))

## [0.8.0](https://github.com/newdave/plane-toolchain/compare/v0.7.0...v0.8.0) (2026-12-06)


### Added

* **cli:** set and show external_id and external_source on tasks (PTC-211) ([1ad8071](https://github.com/newdave/plane-toolchain/commit/1ad80719fa6a5c6c39ed7f28a9d42846c57938ee))


### Fixed

* **ci:** read the real commit when the pull request head is a merge ([#191](https://github.com/newdave/plane-toolchain/issues/191)) ([b6edfba](https://github.com/newdave/plane-toolchain/commit/b6edfba412d32d774dcf4e34e73b978c0802dc9c))
* **cli:** surface Plane HTTP 403 errors with a fixed message and stop task count returning 0 for an inaccessible project (PTC-210) ([1ad8071](https://github.com/newdave/plane-toolchain/commit/1ad80719fa6a5c6c39ed7f28a9d42846c57938ee))
* **release:** find the previous release and require conventional titles (PTC-212) ([#190](https://github.com/newdave/plane-toolchain/issues/190)) ([fdbcc8a](https://github.com/newdave/plane-toolchain/commit/fdbcc8a16b4d7b754f33cdd0e225209ecb8a1e71))

## [0.7.0](https://github.com/newdave/plane-toolchain/compare/v0.6.0...v0.7.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* **install:** short plane-tasks skill and local facade entry (PTC-199) ([#182](https://github.com/newdave/plane-toolchain/issues/182))

### Added

* **install:** short plane-tasks skill and local facade entry (PTC-199) ([#182](https://github.com/newdave/plane-toolchain/issues/182)) ([a972129](https://github.com/newdave/plane-toolchain/commit/a9721297012586a30f4ec3aac8380382a375b75b))
* **install:** update an existing install in place (PTC-207) ([#184](https://github.com/newdave/plane-toolchain/issues/184)) ([f4afdb3](https://github.com/newdave/plane-toolchain/commit/f4afdb3ce6c83c678844526abfae3f8ce33ccb0d))
* **measure:** compare the facade with the hosted baseline (PTC-198) ([#181](https://github.com/newdave/plane-toolchain/issues/181)) ([04e3dc7](https://github.com/newdave/plane-toolchain/commit/04e3dc76ecce41cd83bd5401e3a8784056f671f0))


### Documentation

* **agents:** require documentation updates with every code change ([#183](https://github.com/newdave/plane-toolchain/issues/183)) ([6d62d7d](https://github.com/newdave/plane-toolchain/commit/6d62d7d76d3babebb0f5c254712ebb3ff83d2f8d))
* bring every document up to date (PTC-208) ([#185](https://github.com/newdave/plane-toolchain/issues/185)) ([19cec95](https://github.com/newdave/plane-toolchain/commit/19cec95940cbb54bb168e798696650b087e71f1c))
* lead the README with which release download to pick ([#180](https://github.com/newdave/plane-toolchain/issues/180)) ([a7b8297](https://github.com/newdave/plane-toolchain/commit/a7b8297fe5ba6d2919c71c7d9d142042eb889f4c))

## [0.6.0](https://github.com/newdave/plane-toolchain/compare/v0.5.1...v0.6.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* **cli:** use Plane Pro routes for PQL and Page attachments (PTC-75)
* **install:** connect agents to Plane Cloud MCP over OAuth (PTC-75)
* remove the CE extensions, deploys and plane-sdk (PTC-75)
* remove the CE workspace slug rename tooling (PTC-75)

### Added

* **cli:** add lean read verbs with Markdown output (PTC-193) ([#165](https://github.com/newdave/plane-toolchain/issues/165)) ([a206a7f](https://github.com/newdave/plane-toolchain/commit/a206a7fe434b7267533a097b9ec158ca1e282eb3))
* **cli:** add shared task lifecycle verbs (PTC-195) ([#168](https://github.com/newdave/plane-toolchain/issues/168)) ([bedd129](https://github.com/newdave/plane-toolchain/commit/bedd12981f5813b36810636ae495496b9580c6c2))
* **cli:** link a Page to a task and verify the link (PTC-168) ([#142](https://github.com/newdave/plane-toolchain/issues/142)) ([43f31f7](https://github.com/newdave/plane-toolchain/commit/43f31f7570e98326aa55eb9850b213c9a0fe8c5c))
* **cli:** patch Page sections and create Markdown Pages (PTC-196) ([#171](https://github.com/newdave/plane-toolchain/issues/171)) ([c24b99e](https://github.com/newdave/plane-toolchain/commit/c24b99eb264f6e79f946420ee3dcccc99babd219))
* **cli:** use Plane Pro routes for PQL and Page attachments (PTC-75) ([4e5825a](https://github.com/newdave/plane-toolchain/commit/4e5825a2e8e1ca0eb76458c35e43cacc1dbc0664))
* **cli:** validate Markdown task writes and section edits (PTC-194) ([#169](https://github.com/newdave/plane-toolchain/issues/169)) ([177b360](https://github.com/newdave/plane-toolchain/commit/177b360dab3dc129a383c75a5541fa2ff1bfee35))
* **github:** owner tasks to set Plane Actions variables and secret (PTC-127) ([#134](https://github.com/newdave/plane-toolchain/issues/134)) ([d5e2501](https://github.com/newdave/plane-toolchain/commit/d5e2501fdec050b840bb360d084609b603aeb5d4))
* **install:** add a prompt shim subcommand for consumer repos (PTC-126, PTC-147) ([#138](https://github.com/newdave/plane-toolchain/issues/138)) ([254f47e](https://github.com/newdave/plane-toolchain/commit/254f47e8711177d9b858d173809cb781abead582))
* **install:** connect agents to Plane Cloud MCP over OAuth (PTC-75) ([125174e](https://github.com/newdave/plane-toolchain/commit/125174e077609fa1d544a79736a2444b39d5170a))
* **installer:** select a self-hosted Plane skill (PTC-191) ([#164](https://github.com/newdave/plane-toolchain/issues/164)) ([d689676](https://github.com/newdave/plane-toolchain/commit/d689676fe2f548203cd066eba3a6ae15188ae803))
* **install:** keep installed projects' local Plane files in config/, not .plane/ ([#113](https://github.com/newdave/plane-toolchain/issues/113)) ([7b0029d](https://github.com/newdave/plane-toolchain/commit/7b0029d47d888913338db0301403f2353a1f8adb))
* **mcp-deploy:** report MCP server and SDK versions and contract-test SDK private calls (PTC-164, PTC-165) ([#131](https://github.com/newdave/plane-toolchain/issues/131)) ([1cd9aa3](https://github.com/newdave/plane-toolchain/commit/1cd9aa343004e6809ccf5e43c1c7ac4f2be3966e))
* **mcp:** add local stdio Plane facade (PTC-197) ([#173](https://github.com/newdave/plane-toolchain/issues/173)) ([7d5ecc7](https://github.com/newdave/plane-toolchain/commit/7d5ecc7d231bcec8390058a5b13f2067c6b37e48))
* **measure:** add hosted baseline scenarios (PTC-200) ([#163](https://github.com/newdave/plane-toolchain/issues/163)) ([d83ac44](https://github.com/newdave/plane-toolchain/commit/d83ac445d2b40d8332c925314ea23d2220cf59a8))


### Fixed

* **actions:** document the project input as a UUID (PTC-149) ([#125](https://github.com/newdave/plane-toolchain/issues/125)) ([5639207](https://github.com/newdave/plane-toolchain/commit/5639207b7b282e122a850bd4bff3b2b3bcf9c7a1))
* **cli:** keep sparse project reads and comments lean ([#166](https://github.com/newdave/plane-toolchain/issues/166)) ([8f1c4d0](https://github.com/newdave/plane-toolchain/commit/8f1c4d0555c6fb10409b40691127ecb7bf0a1d1f))
* **evidence:** retry connection errors on read calls (PTC-125) ([#114](https://github.com/newdave/plane-toolchain/issues/114)) ([4598b84](https://github.com/newdave/plane-toolchain/commit/4598b845f6c2049e949abe37a0b46b1af4acd38e))
* **examples:** drop the release event from the write allow-lists (PTC-133) ([#123](https://github.com/newdave/plane-toolchain/issues/123)) ([e59c5ad](https://github.com/newdave/plane-toolchain/commit/e59c5ad61403e8d153f110ea801b56316af4b5ce))
* **installer:** reject any userinfo in PLANE_API_URL (PTC-155) ([#127](https://github.com/newdave/plane-toolchain/issues/127)) ([f59fc0c](https://github.com/newdave/plane-toolchain/commit/f59fc0c6c622e6853f8bd4896c175969772fe8a2))
* **install:** share one skill copy when .claude/skills links to .agents/skills (PTC-145) ([#111](https://github.com/newdave/plane-toolchain/issues/111)) ([f90c039](https://github.com/newdave/plane-toolchain/commit/f90c0390e7fb2ee58760e2b265d129fa0ea7c816))
* **mcp-deploy:** restart and health-check when repairing a pending receipt (PTC-130) ([#115](https://github.com/newdave/plane-toolchain/issues/115)) ([b2f64af](https://github.com/newdave/plane-toolchain/commit/b2f64afa3a71e398e502ae97e748bfabffad644e))
* **mcp:** validate queued verbs and expose task metadata (PTC-197) ([#175](https://github.com/newdave/plane-toolchain/issues/175)) ([5d0e0e6](https://github.com/newdave/plane-toolchain/commit/5d0e0e6ac48f061bb67885648bd080d7e24f4a63))
* **pages-deploy:** detect a changed PLANE_LIVE_URL in apply and check (PTC-150) ([#130](https://github.com/newdave/plane-toolchain/issues/130)) ([7d7426f](https://github.com/newdave/plane-toolchain/commit/7d7426f93512b382b832ee03649551032347b708))
* **pages:** pin the page permission kwargs the guard relies on (PTC-160) ([#143](https://github.com/newdave/plane-toolchain/issues/143)) ([be8c5ec](https://github.com/newdave/plane-toolchain/commit/be8c5ec0234938319aafaf438b8423e4c43ae666))
* **pages:** refuse unsupported ce_page update fields and clarify late-store failures (PTC-154) ([#129](https://github.com/newdave/plane-toolchain/issues/129)) ([27faf1c](https://github.com/newdave/plane-toolchain/commit/27faf1c95ef93f357a38e3934870101c75bf30ac))
* **relations:** skip cross-project related items when inspecting a plan (PTC-131) ([#122](https://github.com/newdave/plane-toolchain/issues/122)) ([b437250](https://github.com/newdave/plane-toolchain/commit/b4372504c33140ef55ccd5e81fbe0e50883e74bf))
* **rename:** emit progress during apply and bound slug lookups (PTC-151, PTC-161) ([#135](https://github.com/newdave/plane-toolchain/issues/135)) ([237b154](https://github.com/newdave/plane-toolchain/commit/237b154bf6ee55d3b9539978b53a2502a496f453))
* **rename:** handle short journal writes before acking (PTC-139) ([#126](https://github.com/newdave/plane-toolchain/issues/126)) ([9a7544e](https://github.com/newdave/plane-toolchain/commit/9a7544eef3248a690989a54c89551f52054a1a2e))
* **rename:** inspect only containers and stop hung in-container dumps (PTC-153, PTC-161) ([#133](https://github.com/newdave/plane-toolchain/issues/133)) ([7d2b446](https://github.com/newdave/plane-toolchain/commit/7d2b4464502fc190da1bada19d7bd2388a255f20))
* **rename:** skip service stop and cache flush when a revert needs no restore (PTC-132) ([#117](https://github.com/newdave/plane-toolchain/issues/117)) ([87babd4](https://github.com/newdave/plane-toolchain/commit/87babd456b03714beaf4cc7e4a6547126bb933d6))
* **session:** treat git errors as tracked for the URL guard (PTC-129) ([#116](https://github.com/newdave/plane-toolchain/issues/116)) ([5ba1708](https://github.com/newdave/plane-toolchain/commit/5ba17082deabe4d41b85d8eefceb67067d3c8358))


### Changed

* **bridge:** choose the secrets file in one place (PTC-163) ([#132](https://github.com/newdave/plane-toolchain/issues/132)) ([4e674fa](https://github.com/newdave/plane-toolchain/commit/4e674fa0995197b97ae022461a29b299aef03c0e))
* **install:** recognise earlier shims by one normalised digest per version (PTC-143) ([#144](https://github.com/newdave/plane-toolchain/issues/144)) ([d3f9858](https://github.com/newdave/plane-toolchain/commit/d3f9858519b98765e393c78488d9180580afe920))
* remove the CE extensions, deploys and plane-sdk (PTC-75) ([56d1ba1](https://github.com/newdave/plane-toolchain/commit/56d1ba10a00baf4b6ee230f3035d2944405ab338))
* remove the CE workspace slug rename tooling (PTC-75) ([295a142](https://github.com/newdave/plane-toolchain/commit/295a142c2e8c74c488af1875a0ca72c0e1e19aa1))


### Documentation

* **decisions:** evaluate CE v1.5.1 for retiring CE extensions (PTC-167) ([#141](https://github.com/newdave/plane-toolchain/issues/141)) ([a9e9e9a](https://github.com/newdave/plane-toolchain/commit/a9e9e9a9556a42800c08f1b0ad25ffe3158401bc))
* **decisions:** note PTC-79 decommission is done in 0006 ([05bef48](https://github.com/newdave/plane-toolchain/commit/05bef483db6dcde926b9593a176990cb1a6321fa))
* **decisions:** record the local MCP facade in 0007 (PTC-192) ([#160](https://github.com/newdave/plane-toolchain/issues/160)) ([393c5f4](https://github.com/newdave/plane-toolchain/commit/393c5f4e871f37672cc7155fc1286b8a33893b72))
* fix stale paths, versions and the priority-clear rule (PTC-157, PTC-158) ([#136](https://github.com/newdave/plane-toolchain/issues/136)) ([f7dcb7d](https://github.com/newdave/plane-toolchain/commit/f7dcb7daa4c8f9351658defc89509ac987490ba0))
* official MCP support matrix and epic route on Plane CE (PTC-166, PTC-170) ([#139](https://github.com/newdave/plane-toolchain/issues/139)) ([34b8e33](https://github.com/newdave/plane-toolchain/commit/34b8e337eba66fe77c56a8e01a5dcff8a250650a))
* **readme:** state that the CLI exists and Pages support update (PTC-135) ([#120](https://github.com/newdave/plane-toolchain/issues/120)) ([fa0b5b6](https://github.com/newdave/plane-toolchain/commit/fa0b5b69dc782a76176f0c6f972f9a1509f9d66c))
* record the hard cutover to Plane Cloud Pro (PTC-75) ([f3933d5](https://github.com/newdave/plane-toolchain/commit/f3933d5279ab45f68f50acb9ac980944ee681687))
* refresh the guides and add community files ([#172](https://github.com/newdave/plane-toolchain/issues/172)) ([3f6a173](https://github.com/newdave/plane-toolchain/commit/3f6a173aa55e4f0e5cb073bfd84c6d5a84e7880a))
* **skill:** require a priority on new tasks ([#107](https://github.com/newdave/plane-toolchain/issues/107)) ([c72e54e](https://github.com/newdave/plane-toolchain/commit/c72e54e66ec9e4dc43f09c13e42ab3041630df40))
* **skill:** trim the plane-tasks reference (PTC-201) ([#161](https://github.com/newdave/plane-toolchain/issues/161)) ([8b249f8](https://github.com/newdave/plane-toolchain/commit/8b249f84b4d95820b9c520751228ae43e750f805))

## [0.5.1] - 2026-11-14

### Added

- `plane-tasks` agent skill and a workflow guide (PTC-116). The project installer now writes `templates/project/skills/plane-tasks/SKILL.md` to `.claude/skills/plane-tasks/SKILL.md` and `.agents/skills/plane-tasks/SKILL.md` and records both in `.plane/install.json` (kind `skill`), so revert removes them (and the directories it created) when unchanged; CRLF copies are accepted. It covers the task lifecycle, `awaiting-decision`, blocked-by rules, `ce_intake` with the issue ID, `ce_page` update limits, planning destinations, task description layout and the `Plane-Tasks:` PR field. `docs/agent-workflow.md` is the longer reference. Existing installs get the skill by revert then apply.
- `PLANE_SSH_TIMEOUT` (PTC-115): seconds for the local SSH session limit of every remote deploy and rename operation, replacing the 6 hour default, so a long workspace rename keeps its local output. It must be from 1 to 604800 (7 days); anything else stops the task before it connects. See `docs/extensions.md`.

### Changed

- `ce_tools.py` (PTC-111): the `ce_workitem_relation`, `ce_intake` and `ce_page` bodies moved out of `main()` into module-level functions that take a client (`run_relation_action`, `run_intake_action`, `run_ce_page`), and every blocking SDK call now goes through one `asyncio.to_thread` helper (`sdk_call`), so the relation and intake tools no longer block the event loop. Tool names, descriptions, argument schemas and CE permissions are unchanged (pinned by a golden registry test); the functions are unit-tested with a fake client and without `plane_mcp`. The file text changed, so the deployed entry-point digest changes: the owner must redeploy the MCP server, and the next release adds the new digest to `RELEASED_ENTRY_POINT_DIGESTS`.
- `plane_toolchain.ids` (PTC-112): UUID, task identifier and relation-type helpers now live in one module used by `cli`, `cli_commands`, `relation_plan` and `settings`, and `task list` and `comment list` share one paging helper. Behaviour is unchanged. `ce_tools.py` ships alone as the MCP server and is untouched; `tests/test_ids.py` pins its local copies to `ids.py`.
- Pages deploy (PTC-115): a failed start in a rollback no longer reports the container as `(stopped)` (it says `start failed, state not verified`), and a rollback that finds no container under the API name says the derived container is `not created` instead of `not under <api>`. The revert recovery (`restore_any`) reports `Rollback incomplete` when its start or rename fails and no API is running, where it used to return silently. An apply rollback whose own inspect of the API name fails (other than `No such`) reads it as holding the derived container, stops and parks it, then puts the original back. A rollback restart of MCP that timed out or failed never reports the previous entry point as restored, even if health looks fine.
- Docs (PTC-115): the Pages health wait is checked after an attempt, so its worst case is about 160 seconds, not 120. The "Saltbox route" gets a line on when to repeat it, and the PTC-92 entry below points to it.
- Rename (PTC-115): the exception class reported for a failed snippet is read from the last 64 KiB of its stderr, not 4 KiB, so a deep traceback still names it.
- `workspace_rename.py` (PTC-110): split into `workspace_rename_receipt`, `_docker`, `_snippet`, `_run`, `_apply` and `_revert`, each with a `SHIPPED` tuple; `workspace_rename` keeps the CLI, the lock and `deploy`, and re-exports every name. The shipped host program has the same functions, constants and entry (only function order differs). Part functions are rebound to the `workspace_rename` namespace, so patching a name there still reaches every caller.
- MCP deploy: `RELEASED_ENTRY_POINT_DIGESTS` gains the v0.5.1 `ce_tools.py` digest, so apply and revert recognise an entry point written by this release even under a stale receipt.

### Fixed

- Pages deploy (PTC-115): the `No such` match after a timed-out Docker call ignores letter case, so a lower-case daemon message still reads as an absent container.
- MCP deploy (PTC-115): a `docker restart` timeout during the rollback is reported on stderr and the health check still runs, so the "still unhealthy after rollback" message is no longer replaced by the timeout.
- Small validation gaps (PTC-109). `ce_tools.py`: `ce_intake` decide refuses a `snoozed_till` that is not an ISO 8601 date or datetime; `relation_result` reports a malformed relation group or row as a `ValueError` instead of a `TypeError`; `FASTMCP_PORT` must be an integer from 1 to 65535. Tool names, descriptions and schemas are unchanged. The file text changed, so the deployed entry-point digest changes again: the owner must redeploy (together with PTC-111). `plane ... --per-page` must be a positive integer and is capped at 100. The project installer rejects control characters in the toolchain path it writes to `local.env`. The workflow examples installer reports the real file count instead of "three". Workspace rename: the `snippet_idle_seconds` override now lives in the run, not in a module global that `run_locked` mutated; the free-space check allows for the journal as well as the dump; and a resume that cannot read the services' state (`docker inspect` failed) refuses and keeps the backup instead of rotating it.

### Tests

- Review gaps (PTC-114): a test that the `plane-prompt.zsh` status cache expires after 30 seconds with no input change. The other seven reviewed cases (tampered installer receipt, bare-URL matcher, Pages rollback failure, SIGTERM mid-swap, empty page body, late Live store after the lock, `label` without `PLANE_API_URL`) already had tests; they are named in the PR. The three fake Docker builders under `tests/support_workspace_rename_*` are now one `make_fake_docker`.
- PTC-115: failure injection covers a Docker call that reports failure but took effect; a real-pipe test for a snippet process that is SIGKILLed mid-line; CI runs `mise run setup` before `mise run check`; the update late-store retrieve runs off the event loop; the old installer receipt test uses the literal v0.4.0 receipt.

## [0.5.0] - 2026-11-14

### Added

- `mise run owner:plane-mcp-mounts:check` (PTC-119): read-only owner task that lists the Plane MCP container's bind mounts (source, destination, mode) over SSH, to find `PLANE_MCP_DIRECTORY`. It reads `PLANE_MCP_SSH` and `PLANE_MCP_CONTAINER` from the environment, validates both, and prints no environment or labels.
- `plane relation plan <file> [--apply] [--pause SECONDS]` (PTC-117): add many `blocked_by` relations from a JSON plan of `{blocked, blocker}` identifier pairs. Dry run by default. It refuses self-links, cycles (including those closed by existing relations, followed transitively up to 500 items), unknown items and items outside the project before any write, adds only missing links through `ce_workitem_relation`, paces writes and rereads each item. It never deletes relations.
- `plane_toolchain.github_evidence` (PTC-120): core rules for GitHub PR gate and delivery evidence, with repository specifics passed as parameters. It parses the visible `Plane-Tasks` field (comments and fences ignored), applies an opt-in maintenance exemption, builds the gate status description and the PR and run evidence comments, and resolves task external IDs through a full paginated listing (it never trusts a server filter). `publish` reads before create, reads back after, and refuses differing content or duplicate identities.
- `plane_toolchain.github_evidence_cli` (PTC-121): `gate` and `evidence` entry points over the core module, with a GitHub REST client (PR, commit PRs, changed files, status), the environment contract the coming actions will set, a Plane preflight that names a 401, 403 or empty project, and read-only retries (429 and 5xx wait 2, 4 and 8 s, or `Retry-After` capped at 30 s; creates are never retried). Every failure becomes a fixed, secret-free cause in a workflow annotation and the job summary. The gate fails closed and reposts its status when an edit changes the body but not the gate fields; evidence skips PRs without a reference field and never fails the gate.
- `plane-pr-gate` and `plane-evidence` composite actions (PTC-122) in `.github/actions/`, ADR 0002 and a "Composite actions: PR gate and evidence" section in `docs/github-actions.md`. Each action installs uv from a SHA-pinned `astral-sh/setup-uv` step (uv 0.13.4, cache on), runs `uv sync --locked --no-dev` against this repository's `uv.lock`, then calls the entry point with every input mapped through `env:`. The gate uses `pull_request_target` with no PR code and fails closed; evidence takes same-repo events only. `lint:ci` now runs zizmor on `.github/actions`.

### Changed

- Pages (PTC-113): `apply` and `revert` share one swap recovery, `recover_swap` (SIGTERM held, undo, then `recover_original` or `restore_any` as the fallback), and apply's retire step uses `sigterm_held`; the inline copies are gone. Behaviour, messages and SIGTERM semantics are unchanged. The shipped Pages remote program text changes (new shipped functions); the derived image source and its digest do not.
- The MCP cursor pagination helper `paginated` moves from `plane_toolchain.github_evidence` to `plane_toolchain.connection` (PTC-118) as the single shared implementation. `github_evidence.paginated` still resolves to it. The CLI readback loop is unchanged: it stops early on a match and tolerates a missing cursor.
- Rename (PTC-113): `run_apply` and `run_revert` run from step tables (`apply_steps`, `revert_steps`) of module-level effects and failure policies (`pre_slug_failure`, `post_slug_failure`, `slug_unclear`, `revert_failure`) in place of nested closures, and each policy has an isolated test. Behaviour, messages and receipt semantics are unchanged. The shipped rename remote program text changes (new shipped functions); the backend snippet and its payload digest do not.
- MCP deploy: `RELEASED_ENTRY_POINT_DIGESTS` gains the v0.5.0 `ce_tools.py` digest, so apply and revert recognise an entry point written by this release even under a stale receipt.

### Security

- The mise `uv` pin moves from 0.9.3 to 0.13.4, past GHSA-hq85-5cpj-mr62 (critical: bundled CA store), GHSA-4gg8-gxpx-9rph, GHSA-pjjw-68hj-v9mw, GHSA-pqhf-p39g-3x64 and GHSA-w476-p2h3-79g9. Dependabot does not scan `mise.toml`; the example workflow pin was already bumped in #63 (PTC-84).
- Bridge and CLI (PTC-102): `PLANE_MCP_URL` is never read from `config/defaults.env` or from any layer git tracks, so a committed URL cannot receive `PLANE_API_KEY`; set it in the environment or a git-ignored layer (`config/local.env`, `.env`, `.plane/local.env`). `scripts/plane-mcp.sh` now checks the exit status of `session.py connection` and stops with a message instead of continuing without the settings.

### Fixed

- Renovate (PTC-106): GitHub Actions updates no longer automerge. Digest updates have no reliable release timestamp, so `minimumReleaseAge` cannot delay them; they now wait for review.
- CI (PTC-107): pull requests run `scripts/check-commit-msg.py` over every PR commit message and the PR title and body (the squash message), so AI attribution trailers cannot land from a clone without hooks. The step uses no secrets and takes SHAs and text through `env:`.
- Pages revert (PTC-104): the parked `<api>-pages-reverted-<ts>` name is checked for a clash and gets `-1` appended until free, through one `unused_name` helper that the `-pages-failed-` name uses too, so two reverts in one second no longer collide. Prune and the revert-recovery policy lookup accept such suffixed names. The shipped Pages remote program text changes; no host state does.
- MCP deploy (PTC-103): `write_atomic` unlinks a stale or symlinked `.tmp` first, creates it with `O_EXCL|O_NOFOLLOW` and always sets the mode (the requested one, else an existing regular file's, else 0600; never a symlink target's), so it never follows a link or keeps old permissions. A corrupt or non-object receipt now fails with `Receipt unreadable; reconcile` instead of a JSON error. The shipped remote program text changes; no host state does.
- Rename (PTC-105): the schema probe no longer reports a `manager` mismatch. Its test, `hasattr(model, "_base_manager")`, held for every Django model, so it guarded nothing; the snippet reads through `all_objects` and falls back to the base manager for a model without one, so no probe is needed. The host receives the program on each run, so no redeploy is needed.
- `ce_page` (PTC-97): list, retrieve, create and the project access check now run their blocking SDK calls in a thread (`asyncio.to_thread`), as update already did, so they no longer stall the event loop.
- Pages (PTC-92): `ce_page` update refuses an empty or whitespace-only `description_html` in the tool and the backend (the default empty argument used to wipe the page); `access` refuses `true` and `false`. Create still accepts an empty body (a new blank page loses nothing). The `ce_tools.py` and `pages_backend.py` payload digests change: redeploy needed, so the MCP compat entry point and Pages must be redeployed (direct route: revert, then apply; or the Saltbox build route, see "Saltbox route" in `docs/extensions.md`). Add the new `ce_tools.py` digest to `RELEASED_ENTRY_POINT_DIGESTS` at release.
- CI runs `mise run setup` and `mise run check` instead of a copied command list, so it also installs the `tools/mcp-remote` lockfile. `cancel-in-progress` applies only to pull requests, so a running push build on the default branch is no longer cancelled before `release.yml` can find its `check` run. GitHub can still cancel a pending (queued) run in the same concurrency group (PTC-100).
- Ruleset: the required `check` status is bound to GitHub Actions (`integration_id` 15368), so another app or the status API cannot satisfy it. The owner must re-apply `.github/rulesets/main.json` (PTC-99).
- Project installer (PTC-98): `revert` records its progress in the receipt like `apply` does (the text each file will be left with, then a mark once restored), so a crash midway no longer leaves an install that refuses every revert with "removed since installation". Rerun `revert` to finish; `apply` and `label` refuse until then. Edits made to files not yet restored are still refused.
- Project installer (PTC-87): `revert` and `apply` refuse a receipt that names a path outside the target (absolute, `..`, or not one of the files the installer plans) before touching any file, so a crafted `.plane/install.json` in a cloned repository cannot rewrite or delete outside files.
- Deploy helper follow-ups to PR #61 (PTC-82): an idempotent MCP `revert` clears a stale `reverting` marker from the receipt; Pages `prune` never removes the newest `<api>-pages-reverted-<digits>` container (the evidence and restart policy a killed revert needs to recover) and skips a container that vanishes between its listing and inspect; a failed Pages build redacts the repository path and any `lookup <host>` DNS host from the stderr tail; a rollback failure is reported on stderr before a deferred SIGTERM exits 143, and the Pages apply restart of the live API after a failed retire is held against SIGTERM too. Real-process tests cover SIGTERM during a failure-triggered Pages rollback. Not changed: the few bytecodes between entering an `except` and `hold_sigterm()` cannot be closed in Python without blocking SIGTERM during the whole health wait, and docker children keep the blocked mask during a rollback on purpose.
- Pages `apply`: when the rollback after a failed swap itself fails (the rename back or the start), it now calls `recover_original` instead of leaving the original API stopped under the backup name, and raises the original error with the recovery error as its context. The rollback never starts a Pages-labelled container, or one it cannot inspect, under the API name. When recovery cannot finish, it may leave the API stopped and prints `Rollback incomplete: ...` naming where each container is; run `apply` again to reconcile (PTC-88).
- Pages `apply` holds SIGTERM across the retire (stop, rename to the backup name, policy update) and merges the two rollback blocks into one that knows whether the rename happened, so a SIGTERM right after the rename restores the original API instead of leaving it stopped under the backup name; a failure before the rename still just starts the API again (PTC-89).
- Pages deploy digest now covers the backend source, the `replacement` create-body function and the Dockerfile, not only `pages_backend.py`, so a change to either re-applies instead of reporting already applied. `check` prints the digest. The digest, and so the image tag and label, changes for every host: `owner:plane-pages:check` reports a source difference until you redeploy. Direct route: revert, then apply. Saltbox route (see "Saltbox route" in `docs/extensions.md`): run `mise run owner:plane-pages:build`, update `plane_role_api_docker_image` in the inventory and the `plane-toolchain.pages.source` label in `plane_role_api_docker_labels_custom`, run `sb install mod-plane`, then run `mise run owner:plane-pages:check` (PTC-90).
- Pages deploy validates the API container and worker names strictly (`[A-Za-z0-9][A-Za-z0-9_.-]*`) in `main` and again in the remote program, so a leading dash such as `--help` or a Unicode name is refused, and URL-encodes the name in the container create request (PTC-101).
- Workspace rename (PTC-82): the orphan sweep ignores read-only `check` snippets (now marked `check:<token>`) instead of refusing or killing them, and an old-format marker makes it refuse with the pid and the kill command instead of an unexplained refusal. The API-container clash check also compares container ids, not only names. `check` probes that `EmailNotificationLog` has no workspace column.
- MCP apply and revert no longer refuse a host entry point whose receipt is stale but whose content is exactly a `ce_tools.py` shipped in a past release (for example after another deploy wrote `server.py` without updating the receipt). Foreign content is still refused; `check` is unchanged. Releases append their digest to `RELEASED_ENTRY_POINT_DIGESTS`.
- Workspace rename (PTC-91): an own-host URL to the old workspace followed by whitespace or prose punctuation (`https://host/acme, see`, `(https://host/acme)`) is now rewritten, and `check` reports it when it will not be. The slug must still not be followed by a slug character, so `acme-two` never matches `acme`, and a dot ends the slug only when no slug character follows it, so own-host file names such as `/acme.png` are left alone.
- Workspace rename (PTC-95): a snippet that crashes before its summary (an import error, say) now fails with its exit code, the exception class and a redacted stderr tail (`check gave no summary (exited with code 1: ModuleNotFoundError; stderr: ...)`) instead of only `gave no summary`. Snippet stderr is captured to a temporary file instead of discarded; non-JSON stdout is still never shown.
- Workspace rename (PTC-93): `check` counts the Description rows the slug step rewrites without Live whose stored `description_binary` keeps the old slug, lists them by id (`Not rebuilt: N in descriptions.description_binary`) and refuses, as does apply, unless `PLANE_RENAME_ALLOW_STALE_BINARIES=1` accepts them. The `rebuild` count no longer includes Description rows, and the slug step's `not_rebuilt` no longer counts comments (they have no binary in Plane CE v1.4.3) or rows with no stored binary.
- Workspace rename (PTC-94): the snippet now waits for the host to acknowledge each journal line on stdin, sent only after the line is fsynced, before the write it covers, so a killed host program can no longer leave a rewritten row without a journal entry (the documented known risk is closed). The snippet runs as `manage.py shell -c <bootstrap>`, which reads a length-prefixed program from stdin and keeps stdin open for the acknowledgements. The row step journals the same single read of each row that it rewrites, instead of a second query.
- Deploy helpers and workspace rename (PTC-96): every Docker CLI call has a timeout (`docker()` and `docker_ok()` default to 5 minutes, `docker build` to 30), and expiry raises `docker <command> timed out after <n> s` without container names, so the usual rollback runs. `docker_ok()` raises on expiry too instead of returning False, so a hung `inspect` never reads as a missing container. Pages health retries a hung probe within its budget, and a hung probe in an apply rollback, `recover_original` or the revert recovery (`restore_any`) starts nothing more, inspects the API name once more (an error other than `No such` is unknown, not missing) and stops it (best effort) unless it holds the unlabelled original, and reports `Rollback incomplete` with where the derived container may be (including a `-pages-failed-` name it was being moved to), then the original error is raised. `run_remote` limits the SSH session to 6 hours (exit 124 with the interrupted guidance). The rename's streamed `pg_dump` and `pg_restore` read-back have 2 hour deadlines and the database size query 2 minutes. `docker()` and `run_remote` keep their signatures; `timeout=` overrides the default.

### Documentation

- ADR 0003 records the bounded `PageVersion` deletion in Pages update (20 versions per page, same page only, oldest first), and a test checks the cap never touches another page's versions. No behaviour change, no redeploy (PTC-108).

## [0.4.0] - 2026-11-14

### Added

- `ce_intake` MCP tool (`decide`): reject, snooze, accept or mark an intake record duplicate through Plane CE's routed `PATCH intake-issues/<id>/`, because the official intake update calls `.../status`, which CE v1.4.3 does not route. Rereads the record and fails if CE ignored the change (non-admin callers). The `ce_tools.py` payload digest changes: redeploy needed.

## [0.3.2] - 2026-11-14

### Fixed

- Workspace rename: the model probe no longer expects an `IssueComment.comment_binary` column, which Plane CE v1.4.3 does not have; the live read-only `check` refused with `Model mismatch: comment.comment_binary (missing)` (PTC-83).

## [0.3.1] - 2026-11-14

### Fixed

- Pages revert: a revert killed after the original was renamed back to `api` but before it started left `api` stopped, and a repeat revert reported "already restored" without starting it. A repeat revert now starts the stopped original, restoring the live restart policy, when a `<api>-pages-reverted-<digits>` container shows the revert was interrupted; a stopped `api` without one is still left alone as stopped on purpose (found by the new kill-injection harness; PTC-80).

### Tests

- Pytest warnings are errors (`filterwarnings = ["error"]`); a coverage floor of 81% is enforced in `mise run check` and CI; a kill-injection harness runs Pages apply and revert killed before and after every docker call (and failed at every call) and proves the next run converges (PTC-80).

### Changed

- Workspace rename: apply and revert share one state machine (`run_context` plus `run_*` helpers and `run_steps`, which runs each step as effect, then advance, and hands failures to the operation's own recovery), so the snippet call, service stop and start, preflight, refusal wrapping, failure reason, drain-gate and warning messages exist once. No behaviour or message change. The `check` plan scan streams rows with `iterator()` like the unfixed scan (PTC-64).
- Python floor raised to 3.12 (`requires-python = ">=3.12"`); only 3.12 is tested (PTC-81).

### Documentation

- ADR 0001 Status now reads "Accepted; partly superseded by Removal (PTC-30)", and its read-both Migration policy, Deprecation window and Agent rule sections carry a historical banner (PTC-81).
- `docs/configuration.md` lists config file locations per context (checkout, installed project, worktree) and records `.deploy/env` as a legacy fallback used only when `config/local.env` is absent; no behaviour change (PTC-81).

## [0.3.0] - 2026-11-14

### Fixed

- Workspace rename: appending to `records.jsonl` after a kill that left a torn final line first repairs the tail (adds the missing newline to a whole record, or truncates a partial one back to the last newline, fsynced), so the new record is no longer glued onto it and lost or refused as a corrupt line (PTC-58).
- Workspace rename: apply and revert take an exclusive `flock` on `run.lock` (0600, private-file checked) in the receipt directory for the whole run and refuse before any stop when another run holds it; `check` takes none (PTC-59).
- Workspace rename: the backup step checks free space in the receipt directory first, then runs `pg_restore -f /dev/null` on the finished dump (every data block read, nothing written) inside the database container and refuses (before any data change, leaving no dump file) if it does not list; `pg_dump` and `pg_restore` failures now carry a bounded stderr tail with quoted values redacted (PTC-61).
- Workspace rename: each Django snippet runs with a per-run `PLANE_RENAME_RUN` marker and an idle deadline (15 minutes without output, restarted on each line). After any abort, timeout or non-zero exit the tool stops the marked process inside the API container (SIGTERM, then SIGKILL, found through `/proc`) and confirms it is gone before services are restarted or the receipt reset; when that cannot be confirmed, services stay as they are and the message says so. Apply and revert first stop any snippet orphaned by an earlier killed run (PTC-60).
- Workspace rename: `check` first probes the Plane CE model assumptions read-only through Django's `_meta` (table names, the unfiltered manager, every field the snippet uses, `workspace_id` on owned models, JSON columns being `jsonb`, binary columns being binary) and refuses on any mismatch, printing each by model and field; apply refuses with it. Also available as the `probe` operation. Not yet run against a real Plane v1.4.3 (PTC-62).
- Workspace rename (review fixes to the above): a revert with no receipt refuses before any Docker call; the drain gate fails fast, with accurate wording, when the workers are already stopped; snippet markers carry a receipt-directory id so a sweep never kills another directory's live run (it refuses instead); `check` scans emit `progress` events and `PLANE_RENAME_SNIPPET_IDLE_SECONDS` sets the idle deadline; stderr tails hide container names; the kill script's wait is bounded; an interrupt with an unconfirmed stop warns on stderr (PTC-59, PTC-60, PTC-61, PTC-63).
- Workspace rename: a queue still not drained after 60 s now refuses (before the slug change: services restart and the receipt returns to `pending`) instead of warning, unless `PLANE_RENAME_ALLOW_UNDRAINED=1` is set; an API container that is also a service container is refused before SSH and on the host; a run on an already complete rename re-runs the health check and says how to archive the receipt directory, and a receipt for a different rename (for example the opposite one) says the same (PTC-63).
- MCP deploy writes the backup atomically (temporary file, fsync, `os.replace`, directory fsync, entry-point mode) before it touches `server.py`. `server.py` is still written in place so the bind-mounted inode survives, but a kill mid-write now recovers: an empty file or a prefix of the new bytes (receipt pending) or of the backup is accepted by `apply` and `revert`, which carry on from the backup, and a failed recovery rolls back to the backup. Foreign content is still refused. The backup-prefix rule needs a `pending` receipt or the new `reverting` marker that revert writes before its rewrite (a final receipt with a shortened `server.py` is refused). Receipt files are now created 0600 (they were 0644). Kill-injection tests cover each write step (PTC-65).
- The Pages and MCP remote programs install a SIGTERM handler (`remote.guarded`): SIGTERM raises `SystemExit(143)` so the existing `BaseException` rollbacks restore the container swap or the entry-point bytes and receipt, prints one line, and later SIGTERMs are ignored. SIGTERM is also blocked (`pthread_sigmask`) during every failure-triggered rollback and delivered once it finishes, so it cannot abort one. Real-process tests send SIGTERM during Pages apply and MCP apply (PTC-66).
- Pages deploy diagnostics and housekeeping: container creation has a socket timeout, always closes the connection and names the HTTP status or error kind; derive and build share one `build_image` helper that keeps stdout quiet and reports the exit code and a bounded stderr tail when the build fails; apply and revert results list retained container names; `owner:plane-pages:prune` lists, and with `PLANE_PAGES_PRUNE=yes` removes, stopped labelled `-pages-reverted-<n>` and `-pages-failed-<n>` derived containers (never the live API, the rollback container, an `-aside` or unlabelled container, or a running one); build failures hide the base image reference; health probes time out after 20 seconds; apply reminds to revert before Compose updates; a failed restart-policy update warns on stderr; the health wait stops after 120 seconds as well as 45 attempts (PTC-68).
- Pages deploy and Docker Compose, documented decision (PTC-67): checked on a scratch Compose project that `docker compose up` removes the derived container and starts the retained original (Pages lost), and `down` removes the retained original. Labels are immutable, so the retained original cannot lose its `com.docker.compose.*` labels; the derived container keeps them too, which makes `up` converge on one container instead of two. `docs/extensions.md` says to revert before Compose updates; tests pin the label sets of the original, derived and retired containers.
- `install_project.py label` refuses HTTP redirects, so the Plane API key is never sent to another host or over plain http; it reports the redirect and asks for the final `PLANE_API_URL` (PTC-72).
- `install_project.py apply` writes a pending receipt first, then the files, then the final receipt. If a write fails midway, `revert` undoes exactly what was written (files still as before are skipped; edited ones are refused) and a repeat `apply` finishes the install. `label` refuses an interrupted installation. The pending receipt marks each file done as it is written, so a file apply never reached stays the user's even if they edit it before revert or the repeat apply. Earlier receipts still revert (PTC-73).
- The installer reads and writes target files as UTF-8 with line endings untouched: a CRLF `AGENTS.md`, `CLAUDE.md` or Codex config gets its block appended in CRLF and reverts byte for byte, and non-ASCII JSON stays unescaped. Invalid UTF-8, a non-object `mcpServers` or `hooks` and a non-list `SessionStart` are refused with a message instead of a traceback, `main` reports any other failure on one line, and a symlinked `CLAUDE.md` or `AGENTS.md` gets a message that says how to fix the layout (PTC-74).
- `install_project.py apply --no-preapprove` installs without adding `plane` to `enabledMcpjsonServers`. The receipt records `approval` (`added`, `listed` or `declined`) for `.claude/settings.json`, and `docs/project-install.md` explains that a committed pre-approval plus the shim runs repository-controlled shell without a prompt (PTC-75).
- The bridge (`scripts/plane-mcp.sh`) stops with a clear message when sops fails to decrypt, refuses a symlinked secrets file, requires the installed `mcp-remote` (local or reused from the main checkout) to match the version in `package-lock.json`, and says so on stderr when git is older than 2.31 and the worktree fallback cannot work. The installed shim strips a pair of quotes and a trailing comment around `PLANE_TOOLCHAIN`; the previous shim stays accepted by revert and is reported as outdated. The zsh prompt caches its status and runs python3 only when its inputs change or after 30 seconds (PTC-76).
- CLI readback is stronger: `task update` compares the normalised body text instead of only checking it is non-empty, `page create` also checks the access level and a non-empty body, and a task identifier whose project differs from an explicit `--project` is a usage error (exit 2) instead of silently overriding it (PTC-77).
- Release and workflow supply chain: the release workflow now requires a successful `check` run on the tagged commit before `gh release create`, and `GH_TOKEN` is scoped to the two steps that use it (with `checks: read` added to the job). The example workflows install uv with `pip install --require-hashes` from `examples/github/uv-requirements.txt` instead of an unhashed version pin. CI runs on `ubuntu-24.04` and asserts the zsh major version it installs (PTC-78).
- The GitHub examples installer refuses a symlink anywhere under `.github` or `.agent-state` (not only the last component), writes files through a temporary file, records the receipt first so an interrupted apply can be completed or reverted, and reports examples that are older than this checkout instead of "already installed". `plane_event.py` completion checks for its own evidence comment and the target state before writing, so a retry after a partial failure no longer duplicates the comment (PTC-79).
- Review fixes for PTC-77..79: body readback compares HTML text nodes (a plain `a < b` no longer causes a false exit 5), installer temp files are created with `O_EXCL|O_NOFOLLOW` so a planted symlink cannot redirect writes, the release gate only counts `check` runs from GitHub Actions, and the release dry run is documented in `CONTRIBUTING.md`.
- Pages backend: a POST or PATCH body that is not a JSON object (list, null, string, number) now returns 400 "Request body must be a JSON object" instead of 500, and a Live conversion reply that is not a JSON object counts as a conversion failure (502, nothing written). The `pages_backend.py` payload digest changed: redeploy needed (`owner:plane-pages:revert`, then `apply`) (PTC-69).
- Pages backend: `ce_page` update no longer polls the database for 12 seconds after commit (it held a sync worker; a few concurrent updates could starve the API). It returns as soon as the write commits, with a `late_store_check` object (`seconds`, `html_sha256`, `compare`, `recheck_after`, `on_difference`) in the response. The async `ce_page` MCP tool waits `seconds` without blocking the event loop, retrieves the page, compares the body digest and returns `late_store: "unchanged"`, or fails naming the page id when a late Live store overwrote the update (replacing the API's 409). The `pages_backend.py` and `ce_tools.py` payload digests changed: redeploy needed (`owner:plane-pages` revert then apply, and `owner:plane-mcp-compat`) (PTC-70).
- Pages backend: tests now encode Plane CE v1.4.3's page permission rules (read from tag `v1.4.3`, `ProjectPagePermission` and the description update): non-owner access to a public page, another owner's private page hidden, guests without `guest_view_all_features` limited to own pages, and the permission-class contract guard. No behaviour change in `pages_backend.py`; `docs/extensions.md` states the permission model and that `ce_workitem_relation` list may return ids from other projects (kept unfiltered, each with its `project_id`). The `ce_tools.py` payload digest changed (docstring only): redeploy needed with the PTC-70 redeploy (PTC-71).

## [0.2.1] - 2026-11-14

### Fixed

- `mcp_deploy`, `pages_deploy` and `workspace_rename` no longer print a local traceback when the remote program fails: the SSH `user@host` and the whole remote program source stayed out of the `CalledProcessError` argv dump. A failure prints the remote's own message (streamed unchanged), then one fixed line, and exits with the remote exit code (1 if unknown). A failed SSH connection (255) prints a fixed message and `LogLevel=QUIET` stops ssh naming the host; Ctrl-C exits 130. An uncaught exception on the host prints `Type: message` instead of a traceback (PTC-57).

## [0.2.0] - 2026-11-14

### Added

- Apply pre-approves the `plane` MCP server by adding it to `enabledMcpjsonServers` in the target's `.claude/settings.json` (created if absent, other keys kept), so Claude connects without an approval prompt. Revert removes the entry only when apply added it, keeps every other edit to the file, and leaves an already-listed `plane` alone. Apply refuses invalid JSON or a non-list value without writing. Receipts from before this change still revert. Repeating apply on an older installation names the outdated shim or missing pre-approval and changes nothing; revert, then apply again to update it (PTC-55, PTC-56).
- `plane` command-line interface over the Plane MCP server (`mise run plane:cli`, `python -m plane_toolchain.cli`): `task list`, `task show`, `task update`, `comment list`, `comment add`, `page list`, `page show`, `page create`, `relation list` and `relation add` print JSON (writes are verified by readback; no Page editing, relation deletion or retries; see `docs/cli.md`), `--project` overrides `PLANE_PROJECT`, and exit codes separate usage (2), configuration (3), MCP failure (4), readback mismatch (5) and interrupt (130). The API key is read from the environment only and never printed. `connection()` accepts an optional environment (PTC-2).
- Workspace slug rename owner runbook, `docs/workspace-rename.md`: prerequisites and environment, the unverified Plane CE v1.4.3 assumptions to check before a live run, `check` refusals, the cache flush dry run, apply states with resume-or-revert guidance per failure, revert and partial restore, known risks, the manual `pg_restore` last resort and the post-run steps. Linked from the README and `docs/extensions.md`; a docs test checks that it names every environment variable and owner task (PTC-42).
- `owner:plane-workspace-rename:check`, `:apply` and `:revert` tasks (`python -m plane_toolchain.workspace_rename`). Slugs and destination come from the environment (`PLANE_RENAME_FROM`, `PLANE_RENAME_TO`, `PLANE_MCP_SSH`, `PLANE_API_CONTAINER`, `PLANE_LIVE_URL`, optional receipt directory, `PLANE_API_URL` and service overrides), are validated before SSH and never printed. The payload and snippet travel on stdin, never in argv, and the remote exit code passes through (PTC-41).
- Installed projects used from a linked git worktree read the main checkout's git-ignored `.plane/local.env` (merged per key, the worktree's own file wins) and `.plane/plane.enc.env`, in place and never copied. The shim also finds `PLANE_TOOLCHAIN` there. The bridge reuses the main checkout's `mcp-remote` only when `tools/mcp-remote/package-lock.json` has the same SHA-256 in both and the bin stays inside the main `node_modules`; otherwise it fails with the `mise run setup` hint. Symlinked main files and a common dir not named `.git` get no fallback. Installs made before this keep working: revert accepts the earlier shim, and repeat apply reports it as outdated without rewriting it (PTC-47).
- `owner:project:label` ensures the `awaiting-decision` label exists in an installed project's Plane project over the REST API (key from the environment only, no network call when settings are missing or Plane is disabled), verifies it by rereading and records its id in the receipt. Installed `AGENTS.md` blocks gain the awaiting-decision rule. Revert never deletes the label. Installations from before this change keep their older block: revert restores them exactly, and apply and label report the block as outdated (PTC-52).
- The workspace rename Django snippet (`workspace_rename_backend.py`) has a read-only `check` that validates the slugs and reports every planned link rewrite per record and field, plus hits it will not fix, as JSON lines with ids, tables, columns and counts only (PTC-34).
- Agents flag a task blocked on a human decision with a comment holding the question and options plus the `awaiting-decision` label, and remove the label when answered (PTC-51).
- `owner:plane-pages:build` builds the derived Pages image from the upstream backend image (or `PLANE_BACKEND_IMAGE`) and prints its tag and source digest, without touching any container. Use it for Saltbox-managed hosts where the running API image is local (PTC-45).
- `ce_page` update replaces an existing Page body. It needs an `expected_updated_at` precondition and `force=true`, disconnects open Live editors first and keeps the old body as a page version (capped at 20). It refuses only if the body changed while editors closed, and reports a late Live overwrite with 409. Both server payloads changed; redeploy them (PTC-44).
- Workspace rename host operations: stop services (beat, queue drain up to 60 s without purging, worker, web, space, admin), restart Live, start in reverse order, and back up the database with `pg_dump` to an owner-only `backup.dump` whose SHA-256 is recorded in the receipt. Only `docker stop`, `start`, `restart` and `exec` are used. Library functions only; no task or CLI yet (PTC-38).
- Workspace rename apply state machine (`workspace_rename.deploy` and the host program `REMOTE`). `check` is read-only. `apply` runs every refusal before the first stop, then steps through `pending`, `stopped`, `backed_up`, `slug_done`, `rows_done`, `cache_done`, `started` and `complete`, each as effect then advance. Kills are resumable: a resume stops services again first and reuses a backup whose SHA-256 matches. If a service is running again before the slug change, the backup is set aside instead. A failure before the slug change restarts the services and resets the receipt to `pending`. It moves the backup and the journal aside under timestamped names (kept, and listed in the receipt), so the next apply takes a fresh dump and journals current originals. An unclear slug step is probed read-only before anything is decided. After the slug change, a failure stops with services down, for resume or revert. Known risk: a kill between the snippet printing a journal line and the host fsyncing it can leave a written row without a journal entry, and only the `pg_dump` backup recovers that row. No task or CLI yet (PTC-39).
- Workspace rename revert (`operation: revert` in the host program `REMOTE`) restores the slug and every journalled field from the receipt, from any partial or complete apply. It steps through `reverting`, `restored`, `started` and `reverted`, each as effect then advance, and a kill at any point is resumable by rerunning revert. Every refusal comes before the first stop: no receipt, a receipt for another rename, an unknown receipt state, a journal without a workspace record, an empty journal past the slug change, or an unclear slug state. The restore reads only the current `records.jsonl` and runs with services stopped. It is skipped when nothing was journalled, or when the slug change never committed. Then the cache is flushed, services start and health runs with the slugs swapped and the journalled workspace id. A partial restore prints every skipped row by id and restarts services, but it is not reported as complete: the receipt stays at `reverting` and the exit code is non-zero. The journal and `backup.dump` are kept; restoring the `pg_dump` backup stays a manual last resort. With nothing journalled, revert still probes the slugs read-only and refuses unless OLD is live and NEW is free. A partial restore restarts services even if recording it in the receipt fails. Apply and check now refuse after a finished revert (archive or move the receipt directory first), and refuse a journal or backup, current or rotated, that has no receipt. No task or CLI yet (PTC-40).
- Project installer (`scripts/install_project.py`, `owner:project:apply`/`revert`) that connects another project to the Plane MCP bridge, registers Codex and Claude session hooks, and adds an AGENTS.md block making Plane the authoritative task system (PTC-48).

### Removed

- **Breaking:** the Pages and MCP deploy helpers no longer read legacy `terrainlink` names, and the migration paths are gone. Pages `check`, `apply` and `revert` and MCP `check`, `apply` and `revert` refuse before any change (Pages `build` only creates an image and does not check) when they find `<api>-before-terrainlink-pages`, the `terrainlink.pages.source` container label on the API container or the backup, `server.py.before-terrainlink-ce`, `terrainlink-ce-receipt.json` or its `.tmp`. The message names what was found. The tripwire fails closed: a failed `docker ps` or `docker inspect` of a listed container refuses the run instead of reading as clean. To upgrade a host that has this state, first run the owner tasks at commit `1cb6153`: Pages `revert` (it consumes the legacy backup and parks the legacy derived container as an inert `<api>-pages-reverted-<ts>`; run `apply` there only if `check` passes there, since it refuses when the deployed digest differs) and MCP `apply` (MCP `revert` there does not migrate). Then run Pages `apply` with this release. Retired `-pages-reverted-*` containers keep the legacy label, are not checked and are left for owner cleanup. A Saltbox host's next build, from this release or the Saltbox role, must write the neutral label, or every operation from this release refuses there. Removed early by owner override of the ADR 0001 deprecation window; `legacy.py` is kept with the four refused names. Server payload digests are unchanged (PTC-30).

### Changed

- TerrainLink is removed from prose, comments and docs. The repository was extracted from TerrainLink under the MIT licence; the README line is dropped and the origin is recorded here, and `LICENSE` is unchanged. Legacy `terrainlink` names remain only as compatibility data in `src/plane_toolchain/legacy.py` and in the migration docs. Both server payload digests changed (`ce_tools.py` and `pages_backend.py` comment wording only, no behaviour change), so hosts need a redeploy by the owner (Saltbox role pin bump, tracked by PTC-53). ADR 0001 is Accepted (PTC-29).
- The Pages deploy helper writes only neutral names: backup container `<name>-before-plane-toolchain-pages`, label `plane-toolchain.pages.source`, image tag `plane-toolchain-pages:<digest16>` and backend module `plane.api.plane_toolchain_pages`. It first read the legacy names and migrated them; PTC-30 removed that, see Removed. Saltbox users set the neutral label after the next `owner:plane-pages:build` (PTC-27).
- The MCP compat deploy writes `server.py.before-plane-toolchain-ce` and `plane-toolchain-ce-receipt.json`. It first read and migrated the legacy names; PTC-30 removed that, see Removed (PTC-28).
- Legacy deploy names are centralised in `plane_toolchain/legacy.py`, with a test that rejects new references elsewhere. Behaviour is unchanged.

### Fixed

- The installed shim, the MCP bridge and every `uv run`/`uv sync` mise task run `uv` with `VIRTUAL_ENV` cleared, so an active unrelated virtualenv no longer triggers the uv "does not match the project environment" warning. The post-apply message names only the `.plane/local.env` values still missing or empty, and otherwise points straight at `.plane/plane.sh enable`. Installs with the previous shim still revert (PTC-56).
- Project install revert accepts installs reformatted by the target's prettier and shfmt hooks. The installed `.mcp.json`, hook JSON and receipt are parsed and only the installed entries removed, not compared as bytes. `.plane/plane.sh` is accepted as shipped and as shfmt v3.14.1 formats it with `-i 0` (tabs, the defaults), `-i 2`, `-i 2 -ci` or `-i 4`, for the current shim and every earlier version. Any other shfmt style, and any content change, is refused: run `git checkout` (or reconcile by hand) on `.plane/plane.sh` before revert (PTC-54).
- The Plane bridge and session status resolve git-ignored `config/local.env`, `config/plane.enc.env` and `tools/mcp-remote/node_modules` from the main checkout when a linked worktree lacks them (`config/local.env` merges per key, the worktree overriding). Only linked worktrees fall back.
- Pages revert accepts a derived container built from older source, so an upgrade can run revert, then apply.
- Restoring the original API (revert, reconcile) checks API health only: the upstream image has no Pages route, so the Pages probe made every revert roll back.

## [0.1.0] - 2026-11-12

### Added

- Plane CE extensions and GitHub Actions integration examples.
- Security policy and pull request template (#10).
- Pinned lint of workflows and shell scripts with actionlint, zizmor and shellcheck (#6).
- Renovate configuration for pinned dependency updates (#11).
- Pre-commit config matching `mise run check` (#15).
- Default-branch ruleset recorded with maintenance commands (#5).
- Tag-triggered release workflow and this changelog (#19).
- Pages deploy health check probes a Pages route (#22).
- Remote deploys survive SSH disconnects; Pages apply reconciles a half-finished run (#24).
- Pages revert finishes an interrupted revert (#25).

### Changed

- Deploy remote programs are built from testable functions (#12).
- Declare `httpx2`, enable ruff `S` rules and use mise Python in CI (#14).
- MCP bridge runs a locked `mcp-remote` tree; Node pinned to 26.13.1 (#20).

### Fixed

- Pages revert recovers from failures and a repeat revert is idempotent (#17).
- MCP compat deploy waits for health, rolls back, and keeps receipts kill-safe (#18).
- Retained rollback containers no longer auto-start (#23).

- Bridge loads checkout connection settings and the encrypted key.
- Default SOPS age key path when the bridge runs outside mise.
- Pages backend returns 404 for missing projects and a slim list payload (#9).
- `PLANE_ENABLED` parser is shared and state files are hardened (#8).
- CE tools canonicalise IDs, guard SDK private calls and use a configurable bind host (#7).

### Security

- Example write workflows allow-list trusted events and fail closed (#13).
- Pages API responses never include internal error text (#16, #21).
