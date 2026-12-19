# Installing into other projects

The installer puts Plane Toolchain into a project, and the same installer keeps it current and removes it. This guide covers prerequisites, installing from a release archive, checking the result with `doctor`, updating, reverting, uninstalling and the launcher helpers that the installer places in `.plane/lib/`. For the values you put in `config/local.env` and where the API key comes from, see [configuration](configuration.md). For symptoms and fixes, see [troubleshooting](troubleshooting.md).

The installer registers Plane Toolchain as the project's `plane` MCP server and uses only the Python standard library. The facade it registers runs locally with uv and forwards requests to the hosted MCP server on Plane Cloud's API-key endpoint. Agents get project-aware task and Page verbs, compact Markdown results and verified writes. The installer never changes your Plane workspace. The facade and the CLI use the same verbs, described in the [facade guide](facade.md).

For a first install, follow the [Cloud quickstart](../README.md#quickstart). For a project that still has the direct hosted OAuth registration, see [Migrating from the hosted OAuth install](#migrating-from-the-hosted-oauth-install).

## Install from a release archive

Release archives are published on the [GitHub releases page](https://github.com/newdave/plane-toolchain/releases). The build script `scripts/build-release-archives.sh` makes three archives for each version: `plane-mcp-cloud-v<version>.zip`, `plane-mcp-selfhosted-v<version>.zip` and `plane-mcp-stdio-v<version>.zip`. The Cloud and self-hosted archives hold the toolchain and the installer. The stdio archive holds only the toolchain, for running the facade from the extracted directory without installing it into a project. It registers only the `plane` server, and its `mise.toml` installs only Python and uv. Every archive contains the complete documentation, so you can read it without a network connection.

### Check the download

Check the archive before you extract it, because the toolchain later runs with your Plane API key. This command needs the [GitHub CLI](https://cli.github.com/), signed in to any GitHub account. It confirms that this repository's release workflow built the exact file you downloaded, and it fails for a file that was changed afterwards or built anywhere else.

```sh
gh attestation verify plane-mcp-cloud-vX.Y.Z.zip \
  --repo newdave/plane-toolchain \
  --signer-workflow newdave/plane-toolchain/.github/workflows/release.yml
```

Releases up to and including v0.29.0 have no attestation, so the command fails for their archives.

Without the GitHub CLI, compare digests. GitHub shows the SHA-256 digest of each archive beside its name on the release page. Run `shasum -a 256 plane-mcp-cloud-vX.Y.Z.zip` on macOS or `sha256sum plane-mcp-cloud-vX.Y.Z.zip` on Linux, and continue only if the two values are the same. This shows that the download is the file GitHub holds, but not who built it.

### Run the installer

Extract the archive into the data directory, `${XDG_DATA_HOME:-$HOME/.local/share}`, then run the installer from the extracted directory.

```sh
sh apply.sh /path/to/project
```

`apply.sh` checks for Python 3.11 or newer and runs `scripts/install_project.py apply` with `--platform` set to the archive's platform. Both the script and the `scripts/plane_install/` package ship in the archive, so keep them together if you copy the installer somewhere else. [CONTRIBUTING.md](../CONTRIBUTING.md) describes what each module does.

If you already have a clone of Plane Toolchain, run the same steps from the clone with mise.

```sh
mise run setup                                        # in this checkout, once
mise run owner:project:apply -- /path/to/project
mise run owner:project:label -- /path/to/project      # optional, needs PLANE_API_KEY
mise run owner:project:update -- /path/to/project     # refresh an existing install in place
mise run owner:project:revert -- /path/to/project
```

Without mise, run `python3 /path/to/plane-toolchain/scripts/install_project.py apply /path/to/project`. Apply accepts these options:

- `--platform cloud` or `--platform selfhosted`. The default is `cloud`.
- `--url`, `--workspace` and `--project` seed the non-secret values in `config/local.env`.
- `--no-preapprove` leaves `enabledMcpjsonServers` alone, as described in [Trust](#trust-committed-pre-approval-runs-repo-controlled-shell).
- `--no-key-prompt` stops apply from ever asking for the API key.
- `--replace-toolchain` replaces a deployed toolchain copy whose content differs, as described in [Toolchain location](#toolchain-location).
- `--force` overwrites an existing, unrecorded skill copy or example workflow and records the new copy. The earlier content is kept, and `revert` restores it.

Apply never accepts the API key as an argument. When it finishes, it lists the `PLANE_MCP_URL`, `PLANE_WORKSPACE` and `PLANE_PROJECT` values that are still missing from `config/local.env`, then points at `.plane/plane.sh enable`. On Plane Cloud you can leave `PLANE_MCP_URL` unset, because the default is `https://mcp.plane.so/http/api-key/mcp`. Only a self-hosted setup needs its own endpoint. The installer and the owner tasks run `uv` with `VIRTUAL_ENV` cleared, so an active unrelated virtualenv gives no uv warning.

After apply, set the connection values, run `bash .plane/plane.sh enable`, restart your Codex or Claude sessions and run [`doctor`](#diagnosing-conflicting-configuration). Create the [`awaiting-decision` label](#provisioning-the-awaiting-decision-label) before an agent first uses `task block`. `bash .plane/plane.sh status` reports the local switch without contacting Plane. If `enable` or `disable` is refused, for example because `config/local.env` is a symlink, it prints one line that names the reason, exits with a non-zero status and leaves the file unchanged.

## What a consumer machine needs

The installed `plane` MCP entry runs `bash .plane/plane.sh mcp`. That launcher is a short dispatcher. It sources the helpers installed beside it in `.plane/lib/` (`localenv.sh`, `release.sh`, `toolchain.sh` and `key.sh`), then starts the toolchain's local stdio facade with `uv run --locked python -m plane_toolchain.facade` from the toolchain directory. The machine needs:

- Python 3.12 or later and [uv](https://docs.astral.sh/uv/).
- The plane-toolchain directory. Apply and update deploy a copy into `${XDG_DATA_HOME:-$HOME/.local/share}`, and the launcher finds it there unless `PLANE_TOOLCHAIN` names another one. See [Toolchain location](#toolchain-location).
- A Plane API key, supplied as `PLANE_API_KEY` in the environment of the process that starts Plane, or kept in a sops-encrypted file. The launcher never stores it, and no shell profile edit is needed.

The launcher, `doctor`, `skills`, `apply.sh`, `update.sh` and the release build script also run the system `python3`, which must be 3.11 or newer, because the installer reads TOML with `tomllib`. The toolchain itself runs under uv. With an older or missing `python3`, each of these prints one line saying that Python 3.11 or newer is needed and stops, without a traceback. The session hook reports the same problem as `Plane: invalid (...)` and still exits cleanly.

mise is not required. The skill's shell form is `bash .plane/plane.sh cli <group> <action>`. When mise is installed, apply and update trust the deployed toolchain's `mise.toml` for you, as [Toolchain location](#toolchain-location) describes.

### Finding the workspace slug and project UUID

Open the project in the Plane web app and read both values from the address. It has the form `https://app.plane.so/WORKSPACE_SLUG/projects/PROJECT_UUID/issues/`. The toolchain cannot look the UUID up for a first install, because it needs a configured project before it makes a request. After that, `bash .plane/plane.sh cli project list` shows the workspace's other projects.

### Saving the key during apply

When `apply` runs with a terminal and no key resolves yet, it asks once for the key. The input is hidden and Enter skips the prompt. If `sops` is installed and an age key exists, apply encrypts `PLANE_API_KEY` into `config/plane.enc.env` with mode 0600, checks that the file decrypts and prints only `Saved encrypted key to config/plane.enc.env`. If no age key exists, apply can create one with `age-keygen` after a y/N question, at `${XDG_CONFIG_HOME:-$HOME/.config}/sops/age/keys.txt`. The key never appears in a plaintext file, an argument or output. Without sops, apply says so and skips the step. It never falls back to plaintext. Without a terminal, or with `--no-key-prompt`, it never asks. Revert removes the encrypted file only if apply created it and it has not changed since. If you replaced the key later, or if the installation predates the recorded digest, revert keeps the file and names it.

### How the launcher finds the key

`mcp` and `cli` look for `PLANE_API_KEY` at launch in this order:

1. The environment, used unchanged.
2. A sops-encrypted file, when `sops` is on the path. The age key is `SOPS_AGE_KEY` or `SOPS_AGE_KEY_FILE` if set. Otherwise it is the first existing of `${XDG_CONFIG_HOME:-$HOME/.config}/sops/age/keys.txt` and `$HOME/Library/Application Support/sops/age/keys.txt`. The candidate files are, in order, `config/plane.enc.env` and `.plane/plane.enc.env` in the project, the same two in the main checkout when the project is a linked worktree, and `${XDG_CONFIG_HOME:-$HOME/.config}/plane-toolchain/plane.enc.env`, which is shared across projects. The first one that decrypts and holds `PLANE_API_KEY` wins.
3. If neither works, the launcher stops with one error that names `PLANE_API_KEY` and the paths it tried.

The launcher gives the age key to `sops` alone. It removes `SOPS_AGE_KEY` and `SOPS_AGE_KEY_FILE` from the environment before it starts the facade or the CLI, so the toolchain process never learns where the private age key is. The API key is exported only to the process the launcher starts. It is never printed, written to disk or passed as an argument. With Plane disabled, the facade starts without a key and lists its tools.

## Migrating from the hosted OAuth install

Earlier installs registered the hosted server at `https://mcp.plane.so/http/mcp` and installed a long skill. To move one, run `update`. It replaces the hosted entry in `.mcp.json` and `.codex/config.toml` with the local facade, and it refreshes the skill, the launcher and the `AGENTS.md` block, provided you have not edited them. Apply reports a hosted-era installation as outdated, with one warning for each hosted entry that tells you to run `update`.

If you edited a managed file so that it no longer matches any version this installer wrote, `update` leaves it unchanged and says so. Restore the installed text or remove your edits, or run `revert` and then `apply` again. Revert still recognises the hosted entry, the long skill and the earlier launcher and `AGENTS.md` block, so it restores the project's files exactly. After the update, store the key and restart the client.

## Selecting self-hosted Plane

Cloud is the default. For self-hosted Plane, first configure the project's `plane` HTTP MCP entry for both Claude and Codex in the owner's approved private configuration, then select the platform explicitly.

```sh
python3 scripts/install_project.py apply /path/to/project --platform selfhosted
```

The installer checks that `.mcp.json` and `.codex/config.toml` hold matching HTTPS self-hosted endpoints. It keeps those owner-managed entries and leaves their authentication to the owner. It installs `plane-tasks-selfhosted` for both clients, together with the shared lifecycle guidance, hooks and local switch. The receipt records the platform and contains no endpoint, and no generated file contains a private connection value.

Each project gets one platform skill. An existing skill for the other platform blocks apply. To switch platform, revert the installation and apply again with the new choice. A repeat apply resumes the recorded platform, including after an interrupted installation. Revert keeps owner-managed connections and removes only unchanged installed files.

The self-hosted skill discovers the server's advertised actions and describes the known limits of older Community Edition releases. It requires verified writes and reports capabilities that are unavailable. The toolchain CLI keeps targeting the hosted service. Self-hosted remote operations, including the optional `awaiting-decision` label setup, use the project's configured MCP connection, and the installer's `label` operation refuses self-hosted installations.

## Supported clients

The installer wires four clients. Each reads the managed block in `AGENTS.md` for instructions.

| Client | Skill | MCP entry |
| --- | --- | --- |
| Claude Code | `.claude/skills/plane-tasks/SKILL.md` | `.mcp.json` |
| Codex | `.agents/skills/plane-tasks/SKILL.md` | `.codex/config.toml` |
| Grok Build | `.agents/skills/plane-tasks/SKILL.md` | `.grok/config.toml` |
| Google Antigravity | `.agents/skills/plane-tasks/SKILL.md` | `.agents/mcp_config.json` |

None of the entries contains a secret. The launcher finds `PLANE_API_KEY` itself, so a client does not need to forward the environment.

## Diagnosing conflicting configuration

Run `bash .plane/plane.sh doctor` in an installed project, or `python3 scripts/install_project.py doctor /path/to/project` from a checkout, to find Plane configuration that conflicts with the project's own. The doctor reads files only, makes no network call and never prints a secret value. It prints one line per finding with the step that repairs it, then a count. It exits with status 1 when a problem remains and 0 otherwise. It also prints which toolchain the launcher resolves and why.

A problem makes Plane work fail or behave unpredictably in this project. The doctor reports these as problems:

- The receipt is missing, invalid or records an interrupted apply, update or revert, or `.plane/plane.sh` exists without a receipt.
- An installed file was edited or removed since installation, so revert would refuse it, or an installed file is an earlier version that update can refresh. This covers the launcher and each helper in `.plane/lib/`.
- The platform skill is missing, or the skill for the other platform is also present, so the agent loads two contradictory sets of instructions.
- `.plane/local.env` still exists beside `config/local.env`, which makes it unused. When it sets values that differ, the doctor names them so that you can move what you want before you delete the file.
- `config/local.env` is missing.
- `PLANE_TOOLCHAIN` is not set and no toolchain is deployed in any of the searched locations.
- `config/local.env`, `.plane/local.env` or `.env` holds a plaintext `PLANE_API_KEY`.
- `PLANE_TOOLCHAIN` does not name a plane-toolchain checkout, or resolves inside the project, which the launcher refuses.
- `config/local.env` or `.plane/local.env` is a symlink, sits in a `config` or `.plane` directory that is a symlink, or is tracked by git, so the launcher ignores it. The launcher also ignores the file when git cannot say whether it is tracked, for example when git is missing or refuses the repository with "dubious ownership", because it fails closed.
- A project MCP file (`.mcp.json`, `.codex/config.toml`, `.grok/config.toml` or `.agents/mcp_config.json`) registers a second Plane server beside `plane`, so agents see two sets of Plane tools.
- `.claude/settings.json` or `.claude/settings.local.json` lists `plane` in `disabledMcpjsonServers`.
- Claude Code has a local-scope `plane` server for this project, which replaces the `.mcp.json` entry, or has recorded a choice to turn the project's `plane` server off.

A warning is a likely surprise that you may have chosen on purpose, so it does not change the exit status:

- An environment variable such as `PLANE_WORKSPACE` or `PLANE_TOOLCHAIN` overrides a different value in `config/local.env`.
- A Plane server is registered at user level for Claude Code (`~/.claude.json`) or Codex (`~/.codex/config.toml`), or as a second local-scope server for this project. A user-level server loads in every project beside the project's own registration.
- A skill whose name starts with `plane` sits in `~/.claude/skills`, `~/.agents/skills` or `~/.codex/skills`, where it loads in every project. The doctor honours `CLAUDE_CONFIG_DIR` and `CODEX_HOME`.

A server counts as a Plane server when its name contains `plane`, or when it points at `plane.so`, runs a `plane.sh` launcher, or runs the `plane_toolchain` or `plane-mcp` modules.

`doctor --fix` first applies the repairs that lose nothing and stay inside the project, then reports what remains. It runs `update` when an installed file is an earlier version. It deletes `.plane/local.env` when `config/local.env` makes it unused and every value in it already matches `config/local.env`. It never deletes a file that holds a key or a different value, never edits a file you changed and never changes user-level configuration. For user-level findings it prints the command for you to run, such as `claude mcp remove <name> -s user` or `codex mcp remove <name>`.

## Updating an existing installation

Run `update` to bring an installation made by an earlier version up to date without reverting it. With the release archive, [check the download](#check-the-download) first, then run `sh update.sh /path/to/project` from the extracted directory. From a checkout, run `mise run owner:project:update -- /path/to/project` or `python3 scripts/install_project.py update /path/to/project`.

### Upgrade order

Upgrade in this order:

1. Download and extract the new release archive into the data directory, beside the earlier one.
2. Keep working. Every installed project's `.plane/plane.sh` finds the newest extracted release on its own, so its facade and CLI start from the new release straight away, even though the launcher is still the earlier version's text. Two things take precedence: a `PLANE_TOOLCHAIN` value in `config/local.env` or the environment, and an unversioned `plane-toolchain` directory in the data directory. A project that uses either stays on that copy until you change it.
3. Run `.plane/plane.sh doctor` in a project when convenient. It reports `shim is not the current version. Run update` as a problem until that project is updated.
4. Run the new release's `update.sh` against each project, one at a time and at a moment that suits it. Update rewrites tracked files in the project, so review and commit its changes there.
5. Run `.plane/plane.sh doctor` again. The launcher problem is gone.

Step 2 works because the new facade still accepts a project started through an earlier launcher. A launcher from v0.15.0 or earlier exports `PLANE_CONFIG_ROOT` but not `PLANE_PROJECT`. When the facade is enabled, finds no `PLANE_PROJECT` in its environment and does find `PLANE_CONFIG_ROOT`, it reads `PLANE_PROJECT` from that project's `config/local.env` with the same reader that the current launcher uses. A facade started with neither variable, for example by running `python -m plane_toolchain.facade` directly, still refuses to start, and so does one whose project configuration names no project.

### What update does to each file

For each file in the receipt, update compares the installed content with every version this installer has written.

- A file that equals an earlier version is replaced with the current one.
- A file that already equals the current version is left alone.
- A file that matches no known version, because you edited it, is left unchanged and named in the output, together with the route to refresh it: restore the installed text or remove your edits, or run revert and then apply again.
- A file that the current version adds and the old installation lacks, such as the Grok Build and Antigravity entries, is installed and recorded in the receipt.

Update keeps the receipt's record of the original project, so a later `revert` still restores your project exactly as it was before the first apply. Update first deploys the running toolchain into the data directory, with the rules in [Toolchain location](#toolchain-location). It stops without writing to the project when a deployed copy with different content exists, unless you pass `--replace-toolchain`.

In `config/local.env`, update changes `PLANE_TOOLCHAIN` only. A value that names an extracted release directory (`plane-mcp-<platform>-v<version>`) is removed, so the launcher finds the newest deployed release. An absolute value that names the toolchain running the update becomes a relative path. A value that names any other checkout is your explicit choice and stays. Every other line stays as it was. Update never reads or changes `config/plane.enc.env` and never asks for a key.

Running update a second time changes nothing and says so. It stops without writing when there is no receipt or an apply or revert was interrupted. When update adds files, it records them in a pending receipt first. If update itself is interrupted, run `update` again. It keeps the added files it had already written, adds the rest and finishes the upgrade. Until then `apply`, `skills` and `doctor` say that an update was interrupted, and `revert` still restores the project exactly.

Update restores a deleted launcher helper, because the launcher cannot start without it. It names any other installed file that is missing and leaves it missing. It also leaves three things alone:

- It does not add a missing `plane` pre-approval to `.claude/settings.json`. The report names it, and revert followed by apply adds it.
- It does not bring the skill back after `skills uninstall`, described in the next section.
- It does not add the example GitHub Actions workflows to an installation made before they existed, because their own receipt sits outside the one update reconciles. Run `apply` again, or `python3 scripts/github_examples.py apply /path/to/project`, to add them.

## Managing the Plane skill

The installed launcher manages the platform skill of an existing installation:

```sh
bash .plane/plane.sh skills install            # add the skill, or restore a copy that was deleted
bash .plane/plane.sh skills install --force    # also overwrite a copy the receipt does not record
bash .plane/plane.sh skills uninstall          # remove the skill
bash .plane/plane.sh skills update             # refresh the skill to the current version
```

The skill follows the platform recorded in `.plane/install.json`: `plane-tasks` for Plane Cloud and `plane-tasks-selfhosted` for self-hosted Plane. It goes to `.claude/skills/<name>/` for Claude Code and `.agents/skills/<name>/` for the other clients, or to a single shared copy when one skills directory is a symlink to the other, exactly as apply places it. The `plane-tasks` skill is a `SKILL.md` file and nine section files beside it, and each file is installed, recorded and removed on its own. The self-hosted skill is a single `SKILL.md`.

Each command records what it does in the receipt, so `revert` still restores the project exactly. Every command is safe to repeat. All three stop without writing when there is no receipt or an apply or revert was interrupted. Restart the client after a change so that it loads the new skill list.

- `install` refuses to overwrite a skill file that the receipt does not record and names it. Pass `--force` to overwrite and record it. The earlier text is kept in the receipt, and `uninstall` and `revert` restore it. Running `install` again also clears a choice recorded by `uninstall`.
- `uninstall` deletes only copies that still match a version the installer wrote. It names any copy you edited and leaves it in place. It records the choice, so a later `update` does not add the skill back.
- `update` refreshes copies that match an earlier version and names any copy you edited. It also adds and records the skill files that the current version has and the installation lacks, such as the section files beside a `SKILL.md` from a release before they existed. It leaves an unrecorded file at such a path alone and names it.

## What apply changes

| Path | Change |
| --- | --- |
| `.plane/plane.sh` | The launcher, with `mcp`, `cli`, `session`, `status`, `prompt`, `enable`, `disable`, `doctor` and `skills` commands. `mcp` starts the local MCP server and `cli` runs the Plane CLI, both with the API key resolved as described above. `doctor` (optionally `--fix`) reports conflicting Plane configuration, and `skills install`, `skills uninstall` and `skills update` manage the installed skill |
| `.plane/lib/localenv.sh`, `.plane/lib/release.sh`, `.plane/lib/toolchain.sh`, `.plane/lib/key.sh` | The helpers the launcher sources, described in [The launcher and its helpers](#the-launcher-and-its-helpers). The receipt records them, update refreshes them and revert removes them with the `.plane/lib` directory |
| `config/.gitignore` | Appends a marked block that ignores local values, encrypted keys and switch state. Created if absent |
| `config/local.env` | Created if absent, with `PLANE_ENABLED=false` and any seeded values. It holds no toolchain path, because the launcher finds the deployed copy. Mode 0600 and git-ignored. An existing file is left as it is |
| `.plane/install.json` | The receipt that revert uses. Commit it with the rest |
| `AGENTS.md` | Appends a marked block that makes Plane authoritative for tasks, status and planning Pages |
| `CLAUDE.md` | Created as `@AGENTS.md` if absent. Gets the same block if it exists without that include |
| `.mcp.json`, `.codex/config.toml` | Add a `plane` stdio server that runs `bash .plane/plane.sh mcp`. The Codex entry forwards `PLANE_API_KEY`, `PLANE_TOOLCHAIN`, `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE` and `XDG_CONFIG_HOME`. Revert also recognises the earlier hosted OAuth entry |
| `.grok/config.toml` | Adds the same `plane` stdio server for Grok Build, as a marked TOML block that keeps your other content. Cloud only |
| `.agents/mcp_config.json` | Adds the same `plane` stdio server for Google Antigravity, merged into any servers already listed. Cloud only |
| `.claude/settings.json`, `.codex/hooks.json` | Add a SessionStart hook that runs `.plane/plane.sh session`. The hook uses the nearest installation between the session's current directory and the top of the Git checkout, so the integration can be installed in a subdirectory, such as one project of a monorepo. Start the client in that subdirectory or below it. `update` replaces the earlier hook, which looked only at the top of the checkout |
| `.claude/skills/plane-tasks/*.md`, `.agents/skills/plane-tasks/*.md` | The `plane-tasks` agent skill, one copy per client. `SKILL.md` holds the rules that always apply and points to the section files `verbs.md` (the actions for ordinary work), `lifecycle.md`, `layout.md`, `intake.md`, `planning.md`, `removal.md` (archive and delete verbs), `config.md` (the owner's switch), `maintenance.md` (`task repair` and `raw`) and `without-facade.md` (economy rules for clients that cannot run the facade), which the agent reads when its work needs them. The source is `skills/plane-tasks/`. See [agent workflow](agent-workflow.md) for the longer reference |
| `.claude/settings.json` | Also adds `plane` to `enabledMcpjsonServers`, so Claude connects without an approval prompt |
| `.github/workflows/*.yml`, `.agent-state/plane-toolchain/workflows.json` | The example GitHub Actions workflows from `examples/github` (a pull request gate and delivery evidence, gated on explicit task IDs; see [GitHub Actions](github-actions.md)), with a receipt so that revert removes them. This step is best effort. It runs after the main integration has succeeded, and a conflict is reported on its own line without undoing anything else |

Apply writes a pending receipt first, then each file, then the final receipt. If a write fails part way (disk full, permissions, a crash), `revert` undoes exactly what was written. Files still as they were are skipped, and a file edited since is refused, as for any revert. Repeating apply finishes the installation instead, and `label` refuses until it is finished.

Text files are read and written as UTF-8 with their line endings untouched. A CRLF `AGENTS.md`, `CLAUDE.md` or Codex config gets its block appended in CRLF, and revert restores it byte for byte. JSON files are rewritten with LF and two-space indentation and keep non-ASCII characters unescaped. A missing final newline is the one thing revert does not undo: it leaves the newline added. A file that is not valid UTF-8, or a JSON file whose `mcpServers`, `hooks` or `SessionStart` value has the wrong type, is refused with a message. So is a symlinked `CLAUDE.md` or `AGENTS.md`. Replace the link with a plain file (for `CLAUDE.md`, one containing `@AGENTS.md`) and apply again.

The skill is installed byte for byte, with no placeholders, so revert can verify it. Revert also accepts it with CRLF line endings. An installation from a release before the section files existed has only `SKILL.md`. `update` replaces it, adds the section files and records each one so that revert removes it. A project records its own naming and organisation choices in its `AGENTS.md`, which the skill tells the agent to follow. Installs made before the skill existed do not get it from a repeat apply. Revert, then apply again.

Apply refuses to overwrite an existing `plane-tasks` skill at either path, and an existing example workflow of the same name, unless you pass `--force`. With `--force` it overwrites the file and records the new copy. The earlier content of a skill file is kept in `.plane/install.json`, and that of a workflow in `.agent-state/plane-toolchain/replaced/`, so that revert can restore it. Commit both with the rest. Versions before this change kept no copy, so a file they overwrote can only be recovered from your Git history. When `.claude/skills` is a symlink to the target's own real `.agents/skills` directory, or the reverse, apply writes and records one copy at the real path, which both clients read. The link may dangle, as in a fresh clone where the linked directory is git-ignored. A skills link to anywhere else is refused.

Apply refuses, without writing anything, when a target already has a `plane` MCP server, a Plane block, a `.plane/plane.sh`, a symlinked path or a file it cannot parse. It also refuses when `.claude/settings.json` is not valid JSON or its `enabledMcpjsonServers` is not a list. Repeating apply on an intact installation changes no files. It only names an outdated launcher or a missing `plane` pre-approval (receipts from before PTC-55). To upgrade an existing installation, run [`update`](#updating-an-existing-installation).

`plane` is appended to `enabledMcpjsonServers` once, and other keys and servers are kept. If `plane` was already listed, the receipt records the file with the hook only, and revert never removes your entry. Otherwise revert removes only the `plane` entry and the hook, so entries or keys you added to the file after apply survive. A file the installer created is deleted when nothing else is left. Receipts from before this record have no such information, and revert leaves the list alone for them.

## Trust: committed pre-approval runs repo-controlled shell

Apply writes two things that anyone who clones the project gets, if they commit them:

- `enabledMcpjsonServers: ["plane"]` in `.claude/settings.json`, which makes Claude start the `plane` MCP server without asking.
- A SessionStart hook that runs `bash .plane/plane.sh`. The launcher is a shell script in the repository, and it runs the status reporter from the toolchain path in `config/local.env`.

Together, opening the project in Claude runs shell code from the repository with no approval prompt. Review the committed `.plane/plane.sh` and the settings diff like any other code that runs on checkout, and install only into projects whose contributors you trust. Pass `--no-preapprove` to apply to leave `enabledMcpjsonServers` alone. Claude then asks before it starts the `plane` server. The hook and the MCP entry are still installed.

The receipt records the outcome under `approval` for `.claude/settings.json`: `added` (apply listed `plane`), `listed` (it was already there) or `declined` (`--no-preapprove`). Revert removes `plane` from the list only for `added`. It cannot tell whether you added `plane` yourself after apply, so for `added` it removes the entry either way. Add it back by hand if you want to keep it after revert.

## Reverting an installation

Revert removes what apply and update installed and restores the files apply changed. Run `mise run owner:project:revert -- /path/to/project`, or `python3 scripts/install_project.py revert /path/to/project`. The release archives hold no `revert.sh`, so use the Python form from the extracted directory.

Revert removes only files that are still as installed. If anything was edited, it refuses and changes nothing, so reconcile the file by hand first.

- JSON files (`.mcp.json`, hook files, the receipt) are parsed and only the installed entries are removed, so a prettier reformat does not block revert.
- The launcher is accepted byte for byte. It is also accepted as shfmt indents it, with tabs, with any `-i` width or with `-ci`, for the current launcher and every earlier version. A shfmt option that changes more than the indentation, and any other edit, is refused. Run `git checkout` on `.plane/plane.sh`, or reconcile it by hand, before revert.
- Revert keeps ignored local files under `.plane/`, together with the `.gitignore` that protects them, and lists them.
- Revert never deletes the deployed toolchain copy, because other projects may use it, and it never deletes the `awaiting-decision` label in Plane.

## Uninstalling

To remove Plane Toolchain from a project completely, run `revert` for that project, then review and commit the result. Apply and revert leave three kinds of files in place, and you remove them if you want a clean machine.

- Ignored local files that revert lists, such as `config/local.env`, and `config/plane.enc.env` when you created it yourself or replaced the key after installation.
- Deployed toolchain copies in `${XDG_DATA_HOME:-$HOME/.local/share}`, named `plane-mcp-<platform>-v<version>`. Delete the old ones when no project needs them.
- User-level registrations that the installer never touches. The `doctor` command names them and prints the command that removes each one.

## Provisioning the awaiting-decision label

Apply never calls Plane. The label is a separate, explicit owner step:

```sh
# PLANE_API_KEY must be in the command's environment (never an argument), for example via sops exec-env
sops exec-env config/plane.enc.env 'mise run owner:project:label -- /path/to/project'
```

The step uses the same hosted MCP connection and key handling as the Plane facade and the CLI. It reads `PLANE_ENABLED`, `PLANE_WORKSPACE`, `PLANE_PROJECT` and the optional `PLANE_MCP_URL` from the target's `config/local.env`, and exported values take precedence. When `PLANE_MCP_URL` is unset it connects to Plane Cloud. A `PLANE_MCP_URL` that comes from a tracked or symlinked `config/local.env`, or from a symlinked `config` directory, is ignored, because a commit could otherwise name a host that receives the key.

The step refuses, before any network call, when the installation receipt is missing, Plane is disabled, a value is missing or invalid, or `PLANE_API_KEY` is not exported. The key is sent only as the bearer credential of that connection and is never printed or written. The connection refuses redirects. The installer has no `PLANE_API_URL` setting and makes no direct REST request.

The step lists the project's labels through the hosted `label` tool and creates `awaiting-decision` (colour `#EF4444`) only if no label of that name exists. Before it writes, it checks that the hosted tool advertises a `create` action. It then rereads the list to verify the label and records the label id under `label` in `.plane/install.json`. Repeating it creates nothing. A same-named label with a different colour or description is reported and left unchanged, with nothing recorded.

Revert never deletes the label, because work items may still use it. It drops the receipt, including the label id, and the rule from the `AGENTS.md` block. Installations made before this rule existed keep their older block unchanged. Revert still restores them exactly, and repeating apply or running the label step reports the block as outdated. To get the current block, run `update`.

## Connection values

The launcher sets `PLANE_CONFIG_ROOT` to the target project. The session reader then reads `PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE` and `PLANE_PROJECT` only from the target's `config/local.env`, and exported values still take precedence. It does not read the target's `.env` or its other `config/` files.

Before it starts the facade, `.plane/plane.sh mcp` exports `PLANE_PROJECT` from that same file when it is not already exported, because the enabled facade accepts the project only from its own environment. An exported value, including one set in the MCP client's configuration, takes precedence over the file, and an exported empty value is replaced by the file value. The agent's MCP client needs no key of its own, because `.plane/plane.sh mcp` resolves `PLANE_API_KEY` as described above. Owner tasks that call Plane (`owner:project:label`) take `PLANE_API_KEY` from the environment. The full list of variables is in the [reference](reference.md#environment-variables).

## The launcher and its helpers

`.plane/plane.sh` is a short dispatcher. It prepares Python and the environment, then starts the session reader, the facade, the CLI, the configuration switch or the installer, and it hands `doctor` and `skills` to the installer. The shell code that has to run before Python can start lives in four helpers that the installer places in `.plane/lib/`, beside the launcher. [Decision 0010](decisions/0010-launcher-is-a-dispatcher-with-sourced-helpers.md) states the rule for what may go into the launcher and what must be written in Python.

| Helper | Purpose |
| --- | --- |
| `localenv.sh` | Finds the project's ignored `local.env` files, refuses one that git tracks, that is a symlink or whose directory is a symlink, and reads the `PLANE_TOOLCHAIN` line as plain text. The file is never sourced. |
| `release.sh` | Compares dotted versions and picks the newest extracted `plane-mcp-<platform>-v<version>` release. |
| `toolchain.sh` | Searches the usual deployment locations and refuses a toolchain that resolves inside the project or its main checkout. |
| `key.sh` | Finds `PLANE_API_KEY` in the environment, or else through sops. The key stays in a shell variable and is never printed, written or passed as an argument. |

The launcher finds its helpers from its own location, not from the current directory. When one is missing it prints `<path>/lib/<name>.sh is missing; run the installer's update command to restore it (see docs/project-install.md).`, exits with status 1 and starts nothing. To restore it, run `update` for the project. Commit the helpers together with the launcher, because the launcher stops when one is missing.

Apply, update, revert and `doctor` treat each helper like the launcher. The receipt records it. Update replaces an unmodified older copy, restores a helper that was deleted and adds the helpers to an install that predates them, as it does for the launcher of v0.23.0. Revert removes them and the empty `.plane/lib` directory. `doctor` reports a helper that is missing, modified or not yet installed. A helper that you edited is left in place and named, as an edited launcher is.

## Toolchain location

### Deployment

Apply and update copy the toolchain they run from into the user data directory, `${XDG_DATA_HOME:-$HOME/.local/share}`, as `plane-mcp-<platform>-v<version>`. The platform is `cloud` or `selfhosted`, as recorded for the project, and the version is the one in `pyproject.toml`. The copy holds the files that `scripts/release-files.txt` lists, which is the list that `scripts/build-release-archives.sh` packages, so it matches the release archive for that platform. That includes `pyproject.toml` and `uv.lock`, because the launcher runs `uv run --locked` inside the toolchain. The installer reads the list from the running toolchain, so it works from a clone and from an extracted release, which has no `.git`.

- The copy is written to a temporary directory in the data directory and renamed into place, so an interrupted copy never leaves a half-written release for the launcher to pick. A failed copy removes its temporary directory.
- When the running toolchain already is that directory, nothing is copied.
- A copy whose release files are identical is reused.
- A copy with different content, for example a development clone with the same version number, is left unchanged, and the installer stops with a message before it changes the project. Pass `--replace-toolchain` to apply or update to replace it.
- The installer refuses a data directory that lies inside the target project. Set `XDG_DATA_HOME` to a directory outside it.
- Revert never deletes the deployed copy. Remove old `plane-mcp-*` directories by hand when no project needs them.
- When `mise` is on the path, apply and update finish the deployment by running `mise trust --quiet <copy>/mise.toml` inside the deployed copy. The copy ships a `mise.toml` that sets an environment and shell hooks, and mise refuses such a file until it is trusted. Where mise shims or shell activation are in use, an untrusted copy makes mise print a `Trust them with mise trust` error when a tool such as `uv` starts in that directory. The step runs for a new copy, for a copy that is reused, and when the running toolchain already is that directory, so a copy deployed by an earlier version is trusted on the next apply or update. Without mise the step is skipped silently. If `mise trust` fails, or does not finish within 30 seconds, the installer prints one line with the reason and carries on, because the installation itself does not depend on mise. Trust applies to that one directory, so each new version's copy is trusted when it is deployed. Review `mise.toml` in the release first if you do not want its hooks to run. `mise trust --untrust` in the copy removes the trust, but the next apply or update trusts the copy again, and it also replaces an earlier `mise trust --ignore` for that file.

A new install writes no `PLANE_TOOLCHAIN` line, so the launcher searches for the deployed copy at run time, in the order below. `doctor` prints which toolchain the launcher resolves and why.

### Pinning a toolchain

To use a particular checkout on purpose, for example while developing plane-toolchain, add `PLANE_TOOLCHAIN=/path/to/plane-toolchain` to `config/local.env`, or export it. A pin wins over the search, and `update` leaves a pin that names a checkout unchanged. Delete the line to return to the deployed copy.

### Reading the value

`PLANE_TOOLCHAIN` in `config/local.env`, or exported, locates the toolchain. The launcher, the session reader and the installer share one set of rules for every `local.env` line.

- A line is `NAME=value`, optionally indented and optionally written as `export NAME=value`, with no spaces around the equals sign.
- The reader drops a trailing ` # comment`, trims spaces around the value and removes one matching pair of single or double quotes, so a doubled pair keeps the inner one.
- A `PLANE_` line in any other form, such as `PLANE_PROJECT = value` or a value with an unpaired quote, is not read, so it never replaces an earlier valid line, and doctor reports it with its line number.
- The launcher and doctor resolve a relative value against the checkout whose `local.env` holds it, so a linked worktree that reads the main checkout's file still finds the toolchain. An exported relative value is resolved against the project.
- Installs made before the deployment step wrote a relative or absolute path there, and it still works. When `PLANE_TOOLCHAIN` names an extracted release directory (`plane-mcp-<platform>-v<version>`), `update` removes it and says so, so the project does not keep running an older release. Doctor warns when the value names a release directory and a newer extracted release sits beside it.

The launcher reads `PLANE_TOOLCHAIN` only from a regular `local.env` that git does not track, so a symlinked or committed `local.env` is ignored, and so is one inside a symlinked `config` or `.plane` directory. It refuses a toolchain whose real path lies inside the project or its main checkout, whether the value came from `local.env` or the environment, and it says so. A pull request therefore cannot point the launcher, which may decrypt your API key, at code inside the repository. The one exception is the plane-toolchain checkout itself, which runs `templates/project/plane.sh` in place as its own launcher.

When `PLANE_TOOLCHAIN` is neither exported nor set in an untracked `local.env`, the launcher searches the usual deployment locations in this order and uses the first that holds a toolchain:

1. `${XDG_DATA_HOME:-$HOME/.local/share}/plane-toolchain`.
2. The newest release in that directory, named `plane-mcp-<platform>-v<version>`. This is the copy that apply and update deploy there, or an archive you extracted there. Versions are compared numerically, so `v0.10.0` is newer than `v0.9.1`. Only one platform is considered. The launcher uses the newest `cloud` release if any is extracted, otherwise the newest `selfhosted` one, otherwise the newest `stdio` one, so releases of different platforms are never mixed.
3. `$HOME/Projects/plane-toolchain`.
4. `$HOME/src/plane-toolchain`.

The inside-the-project rule applies to these locations too. When none of them holds a toolchain, the error names every location searched.

### Shell prompt and worktrees

`.plane/plane.sh prompt` prints one line, `source '<toolchain>/scripts/plane-prompt.zsh' '<project>' '<toolchain>'`, for a zsh hook that shows `[Plane:<state>]` in the prompt. Run it as `eval "$(.plane/plane.sh prompt)"`, for example in a mise `hooks.enter` script, in place of a local copy of the script. The state is the project's. The script's cache re-reads it when the project's `config/local.env`, `config/plane.enc.env`, `.env` or the deprecated `.plane/local.env` changes, or after 30 seconds. Each word is single-quoted, with an embedded `'` written as `'\''`, so a path containing spaces, quotes, `^`, `#` or `~` is read literally even with `extendedglob` set. The command exits 1 with a message when the toolchain is not found. To remove the hook, call `_plane_toolchain_prompt_remove`.

In a linked git worktree of the project, `.plane/plane.sh` and the session hook fall back to the main checkout's git-ignored `config/local.env`, found through `git rev-parse --git-common-dir`. The worktree's own `config/local.env` overrides the main one per key. Files are read in place and never copied. Symlinks and a common dir not named `.git` get no fallback. The installer's key prompt searches the same encrypted key files as the launcher, including the main checkout's, so `apply` in a linked worktree does not ask for a key that already resolves.

## Moving values from `.plane/` to `config/`

Installs made before this layout kept `.plane/local.env`, `.plane/plane.enc.env` and `.plane/enable-backup.json`. They still work. The session reader and `enable` and `disable` use the `.plane/` files while no `config/local.env` exists, and say so on stderr. Once a `config/local.env` exists, `.plane/local.env` is ignored, not merged.

To move one project:

1. Move the three files into `config/`. If `config/local.env` already holds the project's own settings, append the `PLANE_*` lines to it instead.
2. Add the ignore rules from the `config/.gitignore` block described in [What apply changes](#what-apply-changes), then delete `.plane/.gitignore` if it is no longer needed.
3. Revert and apply again, so that the launcher, the `AGENTS.md` block and the receipt are current. Apply reports an install that predates the layout.
