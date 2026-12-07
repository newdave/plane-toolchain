# Reuse

Find the steps and jobs that repeat across jobs and workflows, define each once, and call it
from every place that used a copy. One definition means one place to add a cache, bump an
action SHA or fix a flag, and copies can no longer drift apart.

## Find the repetition

During the inventory, list each job's steps as a normalized sequence (action name without
version, `run:` command without comments). Then look for:

- **Repeated step runs inside different jobs**: checkout, toolchain setup, cache, dependency
  install. This is the most common case: every job starts with the same five steps.
- **Repeated whole jobs**: the same job body in several workflows, varying only in inputs
  (a Docker build in CI and in release, a test job in CI and in a nightly).
- **Copies that have already drifted**: the same setup pinned to different versions, or
  cached in one job and not another. Pick the correct version and record the difference
  in the report.

When a repetition spans a file the user asked you to leave alone (often `release.yml`),
extract nothing from that file: name the repetition under "Left alone" and offer the shared
unit as a follow-up.

Extract by default. When two or more jobs repeat a setup sequence (checkout aside: toolchain
setup, cache, dependency install, or any run of two or more identical steps), move it into a
shared unit, even when the workflow is otherwise small: the next cache or version bump then
lands once. Skip extraction only when the jobs share a checkout step and nothing else, or the
"shared" steps differ in so many inputs that the unit would be a pass-through; name the
skipped repetition and the reason under "Left alone" in the report.

## Look for an existing shared unit first

Before writing a new composite action or reusable workflow, check whether the organization
already publishes one: grep the workflows for `uses: <org>/<repo>/.github/actions/...` or
`.../.github/workflows/...@`, and look at the org's `.github` or `dot-github` repository.
Reuse a shared unit that fits, and pin it to a SHA when the callers already pin. When callers
use a branch ref such as `@main`, keep that ref and list it under "Left alone" as a pinning
item for `gha-workflow-review`. Write a new shared unit in the org repository only when the
user asks; otherwise create it locally in `.github/actions/`.

## Pick the unit

| What repeats | Unit | Why |
|---|---|---|
| A run of steps inside jobs that otherwise differ | **Composite action** in `.github/actions/<name>/action.yml` | Runs inside the calling job: no extra runner, no extra billed minute, and outputs flow straight to later steps. |
| A whole job (runner, permissions, steps), varying by inputs | **Reusable workflow** in `.github/workflows/_<name>.yml` with `on: workflow_call` | Holds `runs-on`, `permissions`, `strategy` and `timeout-minutes`, which a composite action cannot. |
| A run of steps shared across repositories | Composite action or reusable workflow in a shared repository, pinned to a SHA | Same choice, published once. |

The user may ask for reusable workflows by name. Use one wherever whole jobs repeat; where
only a step sequence repeats, use a composite action and say why in the report: a reusable
workflow there would split one job into two runners and bill an extra minute.

Neither unit costs runner time by itself. A reusable workflow's jobs bill as ordinary jobs;
a composite action's steps bill inside the caller's job.

## Composite action

```yaml
# .github/actions/setup-node-pnpm/action.yml
name: Set up Node and pnpm
description: Install the pinned Node and pnpm, restore the pnpm store, install dependencies.
inputs:
  install:
    description: Run pnpm install after setup.
    default: "true"
runs:
  using: composite
  steps:
    - uses: pnpm/action-setup@<full-sha> # vX.Y.Z
    - uses: actions/setup-node@<full-sha> # vX.Y.Z
      with:
        node-version-file: .nvmrc
        cache: pnpm
    - if: inputs.install == 'true'
      shell: bash
      run: pnpm install --frozen-lockfile
```

Call it after checkout (a local action is read from the checked-out tree):

```yaml
    steps:
      - uses: actions/checkout@<full-sha> # vX.Y.Z
      - uses: ./.github/actions/setup-node-pnpm
```

- Every `run:` step in a composite action needs `shell:`.
- Local actions (`./.github/actions/...`) run from the same commit as the workflow: no pin.
- Pass values as `inputs:`; read them through `env:` in `run:` steps, not by interpolating
  `${{ inputs.x }}` into the script.

## Reusable workflow

```yaml
# .github/workflows/_docker-build.yml
name: docker build
on:
  workflow_call:
    inputs:
      push:
        type: boolean
        default: false
      platforms:
        type: string
        default: linux/amd64
    secrets:
      registry-token:
        required: false
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    permissions:
      contents: read
      packages: write
    steps: [...]
```

Caller:

```yaml
  image:
    uses: ./.github/workflows/_docker-build.yml
    with:
      push: ${{ startsWith(github.ref, 'refs/tags/') }}
    secrets:
      registry-token: ${{ secrets.GITHUB_TOKEN }}
```

Rules that bite:

- **Check names change.** A called job reports as `<caller job> / <called job>` (for example
  `image / build`). Moving a required check into a reusable workflow renames it and strands
  branch protection. Route it through the `ci-ok` gate job (see
  [change-gating.md](change-gating.md)), or list the new names in the report's branch
  protection actions.
- **Secrets:** pass the ones the callee needs under `secrets:`. `secrets: inherit` hands it
  every secret the caller can see; use it only for a callee in the same repository that
  needs many of them, and say so in the report.
- **Permissions:** the callee's `GITHUB_TOKEN` can only keep or reduce the caller's
  permissions. Grant at the caller what the callee's jobs need, and no more.
- **Context:** the caller's `env:` does not reach the callee. Pass values as `inputs:`.
- A caller job with `uses:` takes `with`, `secrets`, `needs`, `if`, `strategy`,
  `permissions` and `concurrency`, but no `runs-on` or `steps`.
- GitHub limits nesting depth and the number of reusable workflows one run may call; check
  the current limits in GitHub's docs before nesting callees.
- Start callee file names with `_` so they sort apart from entry workflows and filters can
  match them (`.github/workflows/_*.yml`).

## Gating and shared units

Composite actions and reusable workflows define how jobs build and test, so a change to one
must run every job that uses it. Put `.github/actions/**` and `.github/workflows/_*.yml`
in the shared anchor of the filters for those jobs. Only entry workflows (files with a
trigger other than `workflow_call`) count as workflow-only changes.
