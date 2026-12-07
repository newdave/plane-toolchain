# Change gating

Run each job only when a path that can change its result changed, and keep one always-on
**gate job** as the single required check. Skipped jobs then report as skipped, the gate
passes, and branch protection is satisfied. GitHub counts a job skipped by its `if:` as a
success for a required check, so job-level gating never strands an existing required job
that keeps its name; the gate job matters for renamed, merged and matrix jobs, and lets the
required set shrink to one name.

Gating costs a `changes` job (one billed minute) on every pull request. It pays off when some
paths cannot affect an expensive job. When the run history shows almost no pull-request runs,
or every tracked file feeds every job, leave gating out, keep or add the gate job if any job
is skipped by event or label, and give the reason under "Left alone".

## Why a workflow-level `paths:` filter is not enough

`on.pull_request.paths` / `paths-ignore` skip the whole workflow. A required check that lives
in a skipped workflow never reports, and the pull request waits on "Expected — Waiting for
status to be reported" forever. Use workflow-level filters only on workflows that host no
required check (a separate nightly or e2e workflow, for example). Everything that guards
merges uses job-level gating below.

## Pattern

Filter on `pull_request` only. Every other event (push to the default branch, `merge_group`,
`workflow_dispatch`, a schedule) runs everything: the default branch stays fully tested, its
runs seed the caches that pull requests restore, and the merge queue is the last full gate.

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, labeled]
  push:
    branches: [main]
  merge_group:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  changes:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      contents: read
      pull-requests: read   # paths-filter lists PR files through the REST API
    outputs:
      src: ${{ steps.filter.outputs.src }}
      docs: ${{ steps.filter.outputs.docs }}
      workflows: ${{ steps.filter.outputs.workflows }}
    steps:
      - uses: dorny/paths-filter@<full-sha> # vX.Y.Z
        id: filter
        with:
          filters: |
            shared: &shared
              - 'package.json'
              - 'pnpm-lock.yaml'
              - '.nvmrc'
              - 'tsconfig*.json'
              - '.github/actions/**'
              - '.github/workflows/_*.yml'
            src:
              - *shared
              - 'src/**'
              - 'test/**'
            docs:
              - 'docs/**'
              - '**/*.md'
            workflows:
              - '.github/workflows/**'

  test:
    needs: changes
    if: >-
      ${{ !failure() && !cancelled() && (
        github.event_name != 'pull_request' ||
        needs.changes.outputs.src == 'true' ||
        contains(github.event.pull_request.labels.*.name, 'ci:full') ) }}
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps: [...]

  actionlint:
    needs: changes
    if: >-
      ${{ !failure() && !cancelled() && (
        github.event_name != 'pull_request' ||
        needs.changes.outputs.workflows == 'true' ) }}
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps: [...]

  ci-ok:
    if: always()
    needs: [changes, test, actionlint]
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: Fail when a needed job failed or was cancelled
        env:
          RESULTS: ${{ join(needs.*.result, ' ') }}
        run: |
          echo "needed job results: $RESULTS"
          case " $RESULTS " in
            *" failure "*|*" cancelled "*) exit 1 ;;
          esac
```

How the pieces fit:

- `changes` is skipped on non-PR events. A job that `needs` a skipped job is skipped too,
  unless its `if:` calls a status function. `!failure() && !cancelled()` does that, so the job
  still runs on push and `merge_group`, and still stops when `changes` itself failed.
- `ci-ok` uses `always()` so it reports on every run, and treats `skipped` as a pass. List
  every gated job in its `needs`; a job missing from that list can fail without blocking a
  merge. Tell the user to make `ci-ok` the only required check (from rulesets or branch
  protection; a workflow file cannot set it).
- The `ci:full` label is the escape hatch: adding it re-runs the workflow (`labeled` is in
  `types`) with every job on. Mention it in the report. Adding any other label also re-runs
  the workflow, with the same filters, and that run's `ci-ok` replaces the last one on the
  commit. Let those re-runs do their gated work in full; a `labeled` run that skips work would
  turn a failed `ci-ok` green.
- `${FILTER}_files` outputs hold attacker-controlled file names on fork pull requests. Pass
  them through `env:`, never interpolate them into `run:`.

## Writing filters

- **List what triggers a job, positively.** For exclusions such as "src but not markdown",
  set `predicate-quantifier: 'some-with-excludes'` and add `'!**/*.md'` rules; an exclusion
  is final and a filter of only negations never matches.
- **Shared inputs go in every filter that uses them**: lockfiles, toolchain pins, build and
  test config, composite actions and scripts the job runs. Define them once under an anchor
  (`shared: &shared`) and reference it with `- *shared`.
- **Over-inclusion costs a minute; under-inclusion merges a broken change.** When unsure,
  include the path.
- Quote patterns that start with `*` or `!`, or YAML reads them as aliases and tags.

## Docs-only and workflow-only changes

- **Docs-only:** run the docs checks the repo has (markdown lint, link check, docs build) and
  nothing else. With no docs checks, only `ci-ok` runs.
- **Workflow-only** (entry workflows in `.github/workflows/`, the files with a trigger other
  than `workflow_call`): run `actionlint` (and the repo's existing
  workflow linters) instead of the full suite. The full suite still runs on push to the
  default branch, in the merge queue, on `workflow_dispatch`, and with the `ci:full` label;
  say so in the report, because a workflow edit that changes how tests run is validated
  there rather than on the PR.
- **Composite actions, reusable workflows and scripts under `.github/`** are not
  workflow-only: the jobs that execute them must run. Keep `.github/actions/**`,
  `.github/workflows/_*.yml` (see [reuse.md](reuse.md)) and any `.github/scripts/**` a job
  executes in the shared anchor.

## Monorepos

Give each package its own filter and drive a matrix from the `changes` output (a JSON array of
the filter names that matched):

```yaml
  test:
    needs: changes
    if: ${{ !failure() && !cancelled() && needs.changes.outputs.packages != '[]' }}
    strategy:
      matrix:
        package: ${{ fromJSON(needs.changes.outputs.packages) }}
```

Expose `packages: ${{ steps.filter.outputs.changes }}` from the `changes` job. Guard the empty
array: a matrix over `[]` fails the run instead of skipping. On non-PR events, feed the full
package list instead of the filter output.

## Other event notes

- Tag and release workflows: no path gating; they build what was tagged.
- `pull_request_target` and `workflow_run`: leave their gating alone unless you have also
  worked through `gha-workflow-review`; they run with secrets.
- Scheduled workflows: no gating; the schedule is the point.
