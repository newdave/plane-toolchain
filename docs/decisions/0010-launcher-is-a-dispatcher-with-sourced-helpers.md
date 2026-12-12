# 0010: The launcher is a short dispatcher; shell helpers are sourced, features live in Python
- **Status:** Accepted
- **Date:** 2026-12-12
- **Extends:** 0007, which fixes what the launcher starts and where the API key may travel

## Context
`.plane/plane.sh` is the one file every client, every session hook and the zsh prompt run before any Python code exists. It had grown to about 316 lines of bash. Most of that was the work of finding things: reading `PLANE_TOOLCHAIN` out of ignored `local.env` files, refusing a file that git tracks, picking the newest extracted release, searching the usual deployment locations and decrypting the API key with sops. One file held all of it, so a change to any of those rules meant editing and re-releasing the whole launcher, and the dispatch logic was hard to see among the discovery code. The shell cannot be unit tested as easily as Python, so each extra line of behaviour in it is a line that is harder to trust.

## Decision
### What `plane.sh` may contain
`plane.sh` only dispatches. Its jobs are limited to these:
1. Work out where it lives and which project it serves, and source its helpers.
2. Prepare what Python needs: check that `python3` is new enough, export the values the facade needs from its environment, and remove the variables that must not reach the child process.
3. Start Python: the session reader, the facade, the CLI, the configuration switch or the installer. Upgrades, installation checks (`doctor`) and the skill commands are handed to the installer, which owns the receipt.
4. Print the usage line and the one-line errors that tell a person what is missing.

The launcher never contains MCP or CLI feature logic. It does not decide whether Plane is enabled, which project is selected, whether an install is outdated or what a verb does; Python decides those, and the launcher passes on the answer.

### What may live in a sourced helper
Shell behaviour that has to run before Python can start, because Python itself depends on it, may live in a helper next to the launcher. It must have one clear purpose, and each helper is one file in `templates/project/lib/`, installed as `.plane/lib/`:
- `localenv.sh` finds the project's ignored `local.env` files, refuses one that git tracks or that is a symlink, and parses the `PLANE_TOOLCHAIN` line as text. The file is never sourced.
- `release.sh` compares dotted versions and picks the newest extracted release archive.
- `toolchain.sh` searches the usual deployment locations and refuses a toolchain that sits inside the project or its main checkout.
- `key.sh` finds `PLANE_API_KEY` in the environment or, failing that, through sops.

A helper defines functions and sets the plain shell variables the launcher reads. It never starts the toolchain, never prints or writes the API key and never runs code that a file in the repository supplies.

### What moves to Python
Anything that does not have to run before Python starts belongs in the Python package or the installer, not in bash. The enable state, the project, the outdated-install notice and the installation checks were already Python, and they stay there. A new rule that fits this description is written in Python even if a shell version would be shorter.

### How the helpers are found and installed
The launcher locates its helpers from its own path, never from the current directory. If one is missing it stops with one line naming the file and the way to restore it, and starts nothing, so it is never half configured. The installer installs, records and refreshes each helper like the launcher itself: the receipt names each file, `update` replaces an unmodified older copy and adds the helpers to an install that predates them, `revert` removes them and the `.plane/lib` directory, and `doctor` reports a missing or modified helper. The launcher text of release v0.23.0 is a known earlier version, so `update` replaces it without asking.

## Consequences
- The launcher is now about half its earlier size, and each rule it used to carry has its own file and its own tests.
- An install now consists of five launcher files instead of one. A project that copies only `plane.sh` fails with the missing-helper line instead of running with part of the logic.
- The helpers run with the same trust as the launcher, because both are files of the project. They keep the rules that guard values read from repository-controlled files: tracked or symlinked `local.env` files are ignored, and the toolchain value is read as text.
- A future change to a helper records the outgoing helper's digest in `KNOWN_HELPER_SHA256`, as launcher digests are recorded in `KNOWN_SHIM_SHA256`.
- Moving key lookup into Python is possible later, but it would change where the age key variables are visible and is therefore left for its own task.
