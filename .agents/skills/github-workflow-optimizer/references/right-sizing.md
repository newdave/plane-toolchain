# Right sizing

Size jobs to how GitHub bills them. On GitHub-hosted runners every job is billed on its own,
rounded **up to a whole minute**, at a per-minute rate that rises with the OS (Linux lowest,
then Windows, then macOS, by a large factor) and with runner size. Check GitHub's current
billing docs for the rates; do not quote prices from memory.

    billed minutes per run = Σ over jobs of ceil(job seconds / 60) × rate multiplier
    rounding waste         = Σ ceil(sᵢ / 60) − ceil(Σ sᵢ / 60)

Five 15-second jobs bill 5 minutes; the same work in one job bills 1. Public repositories on
standard GitHub-hosted runners are free: there, optimize wall time and runner queueing, and
treat billed minutes as zero. Self-hosted runners use no GitHub-hosted minutes, but every job
still pays its setup time on the runner.

**Third-party hosted runners** (labels such as `ubicloud-*`, `buildjet-*`, `warp-*`,
`blacksmith-*`) bill through their provider, not GitHub minutes; `run_history.py` reports
them as `third-party` with a GitHub multiplier of 0. Read that provider's billing docs for its
rate and rounding before applying the merge-small-jobs arithmetic below, and report their cost
in provider minutes, not GitHub minutes. Keep the repository's runner choice: moving jobs to
or from a provider changes cost, cache backend and network, so offer it as a separate change.
A job left on `ubuntu-latest` beside third-party ones may be deliberate (for example a
`GITHUB_TOKEN`-only task); ask before moving it.

Take job durations from `gh run view --json jobs` across several runs (use the median), not
from one run.

## Merge small jobs

Merge jobs that each take under about a minute of real work and share their setup (same
runtime, same checkout, same toolchain) into one job. The usual candidates: separate jobs
for each linter, formatter, type checker and spell checker.

Keep a job separate when:

- it needs a different OS, architecture or runner;
- it needs secrets or permissions the others must not have (least privilege wins over a
  minute);
- running it in parallel takes it off the critical path and the user cares about that wall
  time more than the billed minute.

Inside a merged job, a failing step stops later steps and hides their results. Add
`if: ${{ !cancelled() }}` to each check step after the first, so one run reports every
failure, and the job still fails when any step does.

The `changes` and `ci-ok` jobs from change gating each bill a minute per run. That is the
price of gating; it pays off when the skipped jobs are worth more than two minutes. For a
workflow whose whole run is about two minutes, prefer workflow-level `paths-ignore` (if it
hosts no required check) or no gating at all.

## Split the long pole

When one job dominates wall time on the PR critical path, shard it (a test matrix split by
file or by timing) only if each shard's work is much larger than its setup plus a minute:
every shard pays checkout, toolchain and cache restore again. Two to four shards usually
capture most of the gain.

Build once and pass the result: when several jobs rebuild the same thing, build in one job,
`actions/upload-artifact` the output, and download it in the others, when the build takes
longer than upload plus download.

## Matrices

- Drop legs that test nothing distinct (two patch versions of the same runtime, an OS whose
  code path is identical).
- Collapse a matrix of tiny legs into one job that loops over the values.
- `fail-fast: true` (the default) for legs that would all fail the same way; `false` only
  for legs that diagnose different things.
- Expensive legs (macOS, Windows, every browser) belong in the release job first, or on
  push to the default branch second, with the fast leg on pull requests. That changes when
  a failure surfaces: show it as a row of the matrix options table (SKILL.md step 3), and
  apply it when it is the recommended row and the user has authorised changes. Keep a label
  opt-in so a PR can still run the full matrix.
- In a release workflow, run the full matrix as a job that the publish job `needs`, so a
  failing leg blocks the release:

  ```yaml
  jobs:
    test-matrix:
      strategy:
        matrix:
          os: [ubuntu-latest, macos-latest, windows-latest]
      runs-on: ${{ matrix.os }}
      steps: [...]
    publish:
      needs: test-matrix
  ```

  When the user protected the release workflow, propose this instead of applying it.
- A matrix on the PR path can be driven by event:
  `os: ${{ fromJSON(github.event_name == 'pull_request' && '["ubuntu-latest"]' || '["ubuntu-latest","macos-latest","windows-latest"]') }}`.
  Check names then differ between PR and push runs, which is one more reason the gate job
  is the single required check.

## Skip at job level

Put skip conditions in the job's `if:`, not on each step. A job whose steps are all skipped
still starts a runner and bills a minute.

## Timeouts and concurrency

- Set `timeout-minutes` on every job: the default is 360 minutes, so one hung job can bill six
  hours. Default it to twice the job's **pre-optimisation** duration, rounded up to a whole
  minute: the p90 from the run history when there is one (`measured`), else your estimate
  (`estimated`). Base it on the before figure, not the hoped-for after, so a cold-cache run
  never times out. A merged job takes twice the sum of its parts; a job with no history and
  no estimate gets 10. Record each timeout's source in the report.
- Cancel superseded pull-request runs:

  ```yaml
  concurrency:
    group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}
    cancel-in-progress: ${{ github.event_name == 'pull_request' }}
  ```

  Keep `cancel-in-progress` off for pushes to the default branch, releases and deployments:
  cancelling a deploy halfway is worse than paying for it.

## Runner choice

- `ubuntu-latest` is the cheapest standard runner. Move a job off Windows or macOS only when
  it tests nothing OS-specific.
- Arm64 Linux runners (`ubuntu-24.04-arm`) can be cheaper per minute or faster for native
  arm builds; offer them when the toolchain supports arm64.
- A larger runner costs more per minute. It pays only when the job's minutes drop by more
  than the rate rises; compute both before recommending one.
- Remove `needs:` links between jobs that do not use each other's outputs; they serialize the
  run for nothing.
