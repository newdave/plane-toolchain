# Technology stack

This page is a reference for contributors and for anyone who needs to know what the toolchain depends on. Every version below is the one the repository files pin: `pyproject.toml`, `mise.toml`, `uv.lock`, `examples/github/uv-requirements.txt` and `.github/workflows/`. For how the parts fit together, see [architecture.md](architecture.md).

## Languages

| Language | Where it is used |
| --- | --- |
| Python | The facade, the CLI, the verb core, the installer and the example GitHub scripts. `pyproject.toml` requires Python 3.12 or newer, and `mise.toml` pins 3.14.10 for development and CI. |
| Bash | The project launcher `templates/project/plane.sh`, its helpers in `templates/project/lib/` and `scripts/git-land-pr.sh`. |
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
| `markdown-it-py` | `==4.3.0` | Parses Markdown for the conversion to the HTML that Plane stores. |
| `linkify-it-py` | `==2.2.0` | Link detection for `markdown-it-py`. |

`uv.lock` fixes the resolved versions of these and of everything beneath them.

## Development dependencies

These are in the `dev` group of `pyproject.toml`.

| Package | Pinned as | Role |
| --- | --- | --- |
| `pytest` | `>=8,<10` | The test runner. `filterwarnings = ["error"]` turns any warning into a failure. |
| `pytest-cov` | `>=6,<8` | Coverage. The report fails below 96 per cent (`fail_under`), and the comment in `pyproject.toml` says to raise the floor and never lower it. |
| `ruff` | `>=0.14,<1` | Linting and format checking, with a line length of 100. The enabled rule sets are `E4`, `E7`, `E9`, `F` and `S`. |
| `pyyaml` | `>=6,<7` | Reads workflow and configuration files in tests. |

## Build and packaging

The build backend is `hatchling` (`>=1.27,<2`). The package is `plane-toolchain`, licensed under MIT. uv installs it and its locked dependencies with `uv sync --locked`, and every mise task runs Python through `uv run --locked` with `VIRTUAL_ENV` cleared, so an unrelated active virtualenv does not interfere.

The example GitHub workflows bootstrap uv from `examples/github/uv-requirements.txt`, which pins `uv==0.13.4` with hashes and is installed with `pip install --require-hashes`. The pin in `mise.toml` is a different one, for development and CI of this repository.

## mise and the pinned tools

mise installs the tools and runs the tasks. `mise.toml` pins these tools:

| Tool | Version |
| --- | --- |
| python | 3.14.10 |
| uv | 0.13.13 |
| actionlint | 1.7.12 |
| shellcheck | 0.12.0 |
| shfmt | 3.15.0 |
| zizmor (`aqua:zizmorcore/zizmor`) | 1.33.1 |

`mise.toml` sets `UV_PYTHON` to the pinned interpreter, so a local `.venv` matches CI, and sets `PLANE_TOOLCHAIN` to the checkout so the MCP registrations work from any subdirectory or linked worktree. Its tasks include `setup`, `lint`, `lint:ci`, `test`, `check`, `check:full`, `git:land-pr`, `plane:cli`, and the `plane:enable`, `plane:disable` and `plane:status` switch commands. The `owner:` tasks run the installer and the GitHub configuration scripts. [../CONTRIBUTING.md](../CONTRIBUTING.md) explains when to run `check` and when to run `check:full`.

## The launcher and bash

`plane.sh` and its helpers have to run under the bash that ships with macOS, which is version 3.2. A comment in `plane.sh` records one case: a pattern replacement of the form `${word//\'/...}` keeps its backslashes in bash 3.2, so the launcher puts the pattern and replacement in variables. The launcher sets `set -euo pipefail` and finds its helpers from its own location, not from the current directory. The tests run the prompt shim under `/bin/bash` and under the bash on the path. Check any new launcher code against bash 3.2 for that reason.

## sops and age

The API key is never stored in plain text in a project. `key.sh` takes `PLANE_API_KEY` from the environment first. Otherwise it asks sops to decrypt the first candidate among `config/plane.enc.env` and `.plane/plane.enc.env` in the project, the same two paths in the main checkout, and a file under the user's configuration directory. sops finds its age key from `SOPS_AGE_KEY`, from `SOPS_AGE_KEY_FILE`, or from the default age key file, which the launcher hands to sops alone. The launcher removes the age variables before it starts Python. See [configuration.md](configuration.md) for the setup.

## Continuous integration and release

`.github/workflows/ci.yml` runs on `ubuntu-26.04`. It checks commit messages, selects which checks apply with `scripts/select-checks.py`, installs the pinned tools with `jdx/mise-action`, caches uv downloads, runs `mise run setup`, and then runs `mise run check:full`, `mise run lint` and `mise run lint:ci`. All actions are pinned to commit hashes.

| Check | Tool | What it covers |
| --- | --- | --- |
| Python lint and format | ruff | `ruff check .` and `ruff format --check .` |
| Tests and coverage | pytest and pytest-cov | The whole suite with the 96 per cent floor |
| Workflow syntax | actionlint | `.github/workflows/*.yml` and `examples/github/*.yml` |
| Workflow security | zizmor | The same workflows and `.github/actions`, run offline |
| Shell | shellcheck | The launcher, its helpers and `scripts/git-land-pr.sh` |

Releases use release-please, configured by `release-please-config.json` and `.release-please-manifest.json`. After `check` passes on a push to the default branch, `ci.yml` calls `.github/workflows/release.yml`. It keeps one release pull request open and, when that is merged, declares a draft release, tags it and attaches the archives built by `scripts/build-release-archives.sh`. The procedure is in [../CONTRIBUTING.md](../CONTRIBUTING.md).

## Related

- [architecture.md](architecture.md)
- [../CONTRIBUTING.md](../CONTRIBUTING.md)
