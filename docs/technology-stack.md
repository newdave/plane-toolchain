# Technology stack

This page lists what the toolchain depends on, for contributors and anyone auditing it. Every version below is the one the repository files pin: `pyproject.toml`, `mise.toml`, `uv.lock`, `examples/github/uv-requirements.txt` and `.github/workflows/`. For how the parts fit together, see [architecture.md](architecture.md).

## Languages

| Language | Where it is used |
| --- | --- |
| Python | The facade, the CLI, the verb core, the installer and the example GitHub scripts. `pyproject.toml` requires Python 3.12 or newer, and `mise.toml` pins the version for development and CI, listed [below](#mise-and-the-pinned-tools). |
| Bash | The project launcher `templates/project/plane.sh`, its helpers in `templates/project/lib/`, `scripts/git-land-pr.sh` and `scripts/release-tag-commit.sh`. |
| zsh | `scripts/plane-prompt.zsh`, an optional prompt segment, and the mise enter and leave hooks that load it. |

The launcher's session reader and the installer run under whatever `python3` is on the path, and they need Python 3.11 or newer, because they read TOML with `tomllib`. The facade and the CLI run in the project's locked environment under the interpreter that `pyproject.toml` requires.

## Runtime dependencies

These are the entries in `dependencies` in `pyproject.toml`.

| Package | Pinned as | Role |
| --- | --- | --- |
| `mcp` | `==2.3.*` | The MCP Python SDK. The facade is built on its server and the hosted connection uses its Streamable HTTP client and client session. |
| `httpx2` | `>=2.16,<3` | The HTTP client under the hosted connection. `connection.py` builds the client with the headers, the 60 second timeout and the redirect refusal. |
| `jsonschema` | `>=4.26,<5` | Checks arguments and hosted tool schemas. |
| `markdownify` | `==1.2.4` | Converts the HTML that Plane stores into Markdown. |
| `beautifulsoup4` | `==4.15.0` | Parses HTML for the conversion to Markdown. |
| `markdown-it-py` | `==4.4.0` | Parses Markdown for the conversion to the HTML that Plane stores. |
| `linkify-it-py` | `==2.2.1` | Link detection for `markdown-it-py`. |

`uv.lock` fixes the resolved versions of these and of everything beneath them.

## Development dependencies

These are in the `dev` group of `pyproject.toml`.

| Package | Pinned as | Role |
| --- | --- | --- |
| `pytest` | `>=8,<10` | The test runner. `filterwarnings = ["error"]` turns any warning into a failure. |
| `pytest-cov` | `>=6,<8` | Coverage. The report fails below 96 per cent (`fail_under`), and the comment in `pyproject.toml` says to raise the floor and never lower it. |
| `pytest-xdist` | `>=3.8,<4` | Runs the tests in several worker processes. The mise test tasks start one worker per processor, up to six. |
| `ruff` | `>=0.14,<1` | Linting and format checking, with a line length of 100. The enabled rule sets are `B` (bugbear), `E4`, `E7`, `E9`, `F`, `S` (security), `SIM` (simplify) and `UP` (pyupgrade). |
| `pyyaml` | `>=6,<7` | Reads workflow and configuration files in tests. |

## Build and packaging

The build backend is `hatchling` (`>=1.27,<2`). The package is `plane-toolchain`, licensed under MIT. uv installs it and its locked dependencies with `uv sync --locked`. Every mise task runs Python through `uv run --locked` with `VIRTUAL_ENV` cleared, so an unrelated active virtualenv cannot interfere.

The example GitHub workflows bootstrap uv from `examples/github/uv-requirements.txt`, which pins `uv==0.13.17` with hashes and is installed with `pip install --require-hashes`. `mise.toml` and both composite actions pin the same version, and a test fails when any of them differs. When you update uv, replace the hashes with those of the wheels that PyPI lists for the new version.

## mise and the pinned tools

mise installs the tools and runs the tasks. `mise.toml` pins these tools:

| Tool | Version |
| --- | --- |
| python | 3.14.11 |
| uv | 0.13.17 |
| actionlint | 1.7.12 |
| shellcheck | 0.12.0 |
| shfmt | 3.15.0 |
| zizmor (`aqua:zizmorcore/zizmor`) | 1.33.1 |

`mise.toml` sets `UV_PYTHON` to the pinned interpreter, so a local `.venv` matches CI, and sets `PLANE_TOOLCHAIN` to the checkout so the MCP registrations work from any subdirectory or linked worktree. The [reference](reference.md#mise-tasks) lists its tasks. [../CONTRIBUTING.md](../CONTRIBUTING.md) explains when to run `check` and when to run `check:full`.

## The launcher and bash

`plane.sh` starts with `#!/usr/bin/env bash`, so it runs under whichever bash is first on the path, including the bash 3.2 that ships with macOS. A comment in `plane.sh` records one case: in bash 3.2 a pattern replacement of the form `${word//\'/...}` keeps its backslashes, so the launcher puts the pattern and replacement in variables. The launcher sets `set -euo pipefail` and finds its helpers from its own location, not from the current directory. The tests run the prompt shim under `/bin/bash` and under the bash on the path.

## sops and age

The API key is never stored in plain text in a project. `key.sh` takes it from the environment, or decrypts it with sops and an age key. [How the launcher finds the key](project-install.md#how-the-launcher-finds-the-key) gives the order. See [configuration.md](configuration.md) for the setup.

## Continuous integration and release

`.github/workflows/ci.yml` runs on `ubuntu-26.04`. It checks commit messages, selects which checks apply with `scripts/select-checks.py`, installs the pinned tools with `jdx/mise-action`, caches uv downloads, runs `mise run setup`, and then runs `mise run check:full`, `mise run lint` and `mise run lint:ci`. All actions are pinned to commit hashes.

| Check | Tool | What it covers |
| --- | --- | --- |
| Python lint and format | ruff | `ruff check .` and `ruff format --check .` |
| Tests and coverage | pytest, pytest-xdist and pytest-cov | The whole suite in parallel, with the 96 per cent floor over the combined coverage |
| Workflow syntax | actionlint | `.github/workflows/*.yml`, `examples/github/*.yml` and the example workflows in `.agents/skills` |
| Workflow security | zizmor | The same workflows and `.github/actions`, run offline |
| Shell | shellcheck | Every tracked `.sh` file |
| Prompt script | `zsh -n` | The syntax of `scripts/plane-prompt.zsh` |
| Oldest Python | pytest | The whole suite again on Python 3.12, when the full suite is selected |

Releases use release-please, configured by `release-please-config.json` and `.release-please-manifest.json`. After `check` passes on a push to the default branch, `ci.yml` calls `.github/workflows/release.yml`. It keeps one release pull request open and, when that is merged, declares a draft release, tags it and attaches the archives built by `scripts/build-release-archives.sh`. The procedure is in [../CONTRIBUTING.md](../CONTRIBUTING.md).

## Related

- [architecture.md](architecture.md)
- [../CONTRIBUTING.md](../CONTRIBUTING.md)
