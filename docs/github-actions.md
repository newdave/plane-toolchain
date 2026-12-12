# GitHub Actions integration

The examples call the hosted Plane MCP server with the same authentication and permission checks as interactive clients. They are stored outside `.github/workflows/` and do not run automatically.

| Example | Trigger | Plane effect |
| --- | --- | --- |
| `plane-check.yml` | Manual dispatch | Retrieve the configured project; no writes |
| `plane-comment.yml` | Manual dispatch on the default branch | Append a workflow-run link to an explicit work item |
| `plane-complete.yml` | Reusable workflow called after verified deployment | Append evidence, then complete the task that owns the release or deployment |
| `plane-commits.yml` | Push to the default branch | Comment on each task named by a `Plane-Tasks:` trailer in a pushed commit; no state change |

The examples never mark a code-change task Done. The agent or person who merges a change moves its task to Done once its acceptance is met, and links it to the open task for the next release or deployment. `plane-complete.yml` completes that release or deployment task after the deployment is verified. A release may contain several tasks, so adapt task selection to your release process rather than guessing from PR titles.

## Configure a consuming repository

Set these GitHub Actions repository variables through your normal repository configuration process:

| Variable | Value |
| --- | --- |
| `PLANE_ENABLED` | `true` to allow the example jobs |
| `PLANE_TOOLCHAIN_REF` | Reviewed full 40-character commit SHA from this repository |
| `PLANE_MCP_URL` | Hosted HTTPS streamable HTTP endpoint; on Plane Cloud this is `https://mcp.plane.so/http/api-key/mcp` |
| `PLANE_WORKSPACE` | Workspace slug |
| `PLANE_PROJECT` | Project UUID |
| `PLANE_DONE_STATE_ID` | UUID of that project's completed state; completion example only |

Store `PLANE_API_KEY` as an Actions secret. Use a dedicated Plane identity with only the project access your automation needs. Ensure GitHub-hosted runners can reach the endpoint, or choose a trusted runner with network access. No credentials or repository variables have been configured by publishing these examples.

The workflows validate the toolchain revision before checkout and fetch that exact revision into `.plane-toolchain`. Dependencies come from its lockfile. They do not execute pull-request code. They grant only `contents: read` on GitHub; Plane writes use the separate Plane key.

## Pinning a release

Releases are published by release-please (see [Releases](../CONTRIBUTING.md#releases-and-the-release-dry-run)). Each tagged release (`v0.x.y`, see `CHANGELOG.md` and the [releases page](https://github.com/newdave/plane-toolchain/releases)) lists its commit in the release notes as `Pin: <sha>`. Set `PLANE_TOOLCHAIN_REF` to that full 40-character commit SHA, not the tag. Tags can move; a SHA cannot.

Renovate keeps the `uses:` action SHAs in your workflows current, but it cannot track `PLANE_TOOLCHAIN_REF`. Bump that variable by hand to the commit SHA printed as `Pin:` in the release notes.

## Trusted events and failed preconditions

Both write examples start with a secret-free `preconditions` job. The write job `needs:` it, so a refused run fails visibly (red, with an `::error::` message) instead of a skipped job reporting success. It fails unless `PLANE_ENABLED` is `true`, the event is allow-listed, and the ref is the default branch. The completion example also fails unless `deployment_verified` is `true`.

Allowed events are `workflow_dispatch`, `push` and `schedule`. Everything else is refused, including `release` (its runs use a tag ref, so the default-branch check can never pass), `pull_request`, `pull_request_target`, `issue_comment`, `workflow_run` and `pull_request_review`. In a reusable workflow, `github.event_name` is the event of the calling workflow, so the allow-list checks the caller. `plane_event.py` repeats the same allow-list from `GITHUB_EVENT_NAME` and fails closed when it is missing. Jobs holding `PLANE_API_KEY` install with `uv sync --locked --no-dev`. uv itself is bootstrapped with `pip install --require-hashes` from `examples/github/uv-requirements.txt`; regenerate the hashes from the PyPI release files when you bump uv.

## Install or remove the examples

From this checkout, install examples into a target checkout using paired owner tasks:

```sh
mise run owner:github-examples:apply -- /path/to/your/checkout
mise run owner:github-examples:revert -- /path/to/your/checkout
```

Installation refuses to overwrite existing files and refuses any symlink under `.github` or `.agent-state`. It records every file in the receipt before placing any, so an interrupted apply is completed by running apply again or undone by revert. If this checkout ships newer examples than the receipt records, apply stops and asks you to revert, then apply again. Removal checks the installation receipt and refuses to remove changed files. Review and commit the resulting workflow files in the consuming repository. No example is installed by setup.

After installing, run **Check Plane MCP** from the Actions tab. Then run **Record Plane evidence** from the default branch with a work-item UUID in the configured project. Each new workflow run appends a comment. Rerunning the same workflow run finds its own comment (and, for completion, the state already set) and does not repeat them. Failed writes are not automatically retried; check Plane before running again.

## Set the Plane variables and secret

Three owner tasks set, remove and report the variables the composite actions read (`PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE`, `PLANE_PROJECT`) and the `PLANE_API_KEY` secret. They need an authenticated `gh` and admin access to the repository. `REPO` is `[HOST[:PORT]/]OWNER/REPO`; a GitHub Enterprise host keeps its port. A value starting with `-` is refused.

```sh
export PLANE_MCP_URL=... PLANE_WORKSPACE=... PLANE_PROJECT=<uuid> PLANE_API_KEY=...
mise run owner:github-config:apply -- /path/to/your/checkout OWNER/REPO
mise run owner:github-config:check -- OWNER/REPO
mise run owner:github-config:revert -- /path/to/your/checkout
```

Values are validated like the session settings (`PLANE_PROJECT` must be a UUID, `PLANE_MCP_URL` HTTPS). `PLANE_ENABLED` is set to `true`. The API key comes from the environment only and goes to `gh secret set` on stdin: never argv, a file or output. `gh` runs without `PLANE_API_KEY` in its own environment.

Apply refuses a name that already exists and was not set by a previous apply, and refuses an owned variable whose value was edited since, so it never overwrites your configuration. It records the names it sets, with a hash of each variable value, in `.agent-state/plane-toolchain/github-config.json` in the checkout. That directory carries its own `.gitignore` (`*`) because the receipt names the repository; it also covers the github-examples receipt in the same directory, and revert leaves it in place. A symlinked `.gitignore` is refused. The receipt is written before anything is set (including the secret, which is safe because apply refuses a secret it did not set), so an interrupted apply is finished by running apply again or undone by revert. One narrow window remains: if the first apply is interrupted before `gh secret set` succeeds, the receipt already claims the secret, so if someone then creates their own `PLANE_API_KEY` secret, it has no recorded update time and a later apply or revert refuses it until you pass `--force-secret`. Re-run apply right after an interrupted one. The receipt also records the update time that GitHub reports for the secret (`gh secret list` shows it as `updatedAt`), never the value. If the owner rotates `PLANE_API_KEY` in GitHub after apply, both a later apply and revert see a different update time, refuse and leave the secret alone, because they cannot tell your new key from the one apply set. A receipt that has no recorded update time, such as one from an apply that was interrupted after setting the secret or one written by an older version of this script, is refused the same way. Pass `--force-secret` to apply or revert (for example `mise run owner:github-config:revert -- /path/to/your/checkout --force-secret`) to overwrite or delete the secret anyway. Revert removes only what the receipt lists and refuses a variable whose value changed since apply. `check` prints which variables and whether the secret exist (as `secret: set` or `secret: missing`), never a value.

Always pass `REPO` explicitly. The tasks never use `gh repo set-default`, so a fork checkout whose default points at the upstream repository cannot send the variables or key there by accident. Confirm the repository name before you run apply; the key is sent to that repository.

## Call completion after deployment

Add a caller job only after your existing deploy job verifies both the expected deployed revision and service health. This fragment assumes your deploy job emits a `verified` output set to the string `true` only after those checks pass:

```yaml
jobs:
  # Your existing deploy job belongs here and must produce outputs.verified.
  plane:
    needs: deploy
    if: needs.deploy.result == 'success' && needs.deploy.outputs.verified == 'true'
    uses: ./.github/workflows/plane-complete.yml
    with:
      workitem_id: ${{ vars.RELEASE_WORKITEM_ID }}
      deployment_verified: true
    secrets:
      PLANE_API_KEY: ${{ secrets.PLANE_API_KEY }}
```

`RELEASE_WORKITEM_ID` identifies one approved release task. For multiple tasks, explicitly map the verified release scope to task UUIDs before adapting the example. The boolean is a caller assertion; the reusable workflow cannot prove your application's deployment independently.

The driver retrieves the task in the configured project, verifies the target state belongs to the completed group, posts and rereads evidence, then updates and rereads status. A failed comment verification stops before the state change. An uncertain remote write fails the job without retries. GitHub concurrency limits overlapping invocations for a task; it is not a transaction with Plane and does not coordinate other clients.

## Composite actions: PR gate and evidence

Two composite actions tie pull requests to Plane tasks. `plane-pr-gate` posts the `Plane task references` status from the `Plane-Tasks` field in the PR body (1 to 3 IDs). `plane-evidence` comments CI and build results on those tasks. Both write comments and a status only. They never change a task's state and never record deployed health.

Each ID is the task's Plane identifier: the project's short identifier, a hyphen and the task's number, for example `PTC-12`. An ID resolves only in the project that the `project` input names, so an ID with another project's identifier fails the gate as a missing task without any lookup. The gate and the evidence commands read each distinct ID with one hosted retrieve by identifier, which asks Plane for only the task's id, number and project. They never page through the whole project, so the number of requests depends on how many IDs you reference and not on how many tasks the project holds. A task that does not exist, or whose project is not the one named by the `project` input, fails closed as a missing task before any comment is written. Tasks need no other setup.

Pin each action to a full 40-character commit SHA: copy the `Pin:` line from the release notes. A tag or branch is not accepted. The actions run with your Plane key.

| Input | Default | Used by | Meaning |
|---|---|---|---|
| `plane-api-key` | none | both | Dedicated bot key. Required for the gate. May be empty for evidence, which then skips. |
| `mcp-url` | none | both | Plane MCP endpoint. Required. |
| `workspace` | none | both | Workspace slug. Required. |
| `project` | none | both | Project UUID the references resolve in, not the short identifier such as `PTC`. Resolve it with the authenticated MCP project tool (see [configuration](configuration.md)). Required. |
| `comment-source` | none | both | Name that marks the comments the action writes, so that a rerun does not post them twice. Required. |
| `github-token` | `github.token` | both | Token for GitHub API reads and the gate's status write. |
| `github-enterprise-host` | empty | both | Host, and port if any, of a GitHub Enterprise Server that may receive `github-token`. Empty allows only `api.github.com`. |
| `references-field` | `Plane-Tasks` | both | PR body field that lists task IDs. |
| `references-pattern` | `[A-Z][A-Z0-9]*-\d+[A-Z]?` | both | Pattern each ID must match. |
| `references-min`, `references-max` | `1`, `3` | both | Bounds on the ID count. One to three is only the default; the gate's error names the bounds you configured, for example `Plane-Tasks requires 2 to 5 stable task IDs`. |
| `maintenance-field` | empty (off) | both | Field carrying the maintenance value. Empty turns the exemption off. |
| `maintenance-value` | `dependency-update` | both | Value that marks a maintenance PR. |
| `maintenance-author`, `maintenance-title-prefix`, `maintenance-branch-prefix`, `maintenance-base` | empty | both | Conditions a maintenance PR must meet. |
| `maintenance-allowed-files` | empty | both | Newline list of files a maintenance PR may change. |
| `label` | `github.workflow` | evidence | Label in the comment. |
| `conclusion`, `needs` | empty | evidence | Set exactly one: a result (`success`, `failure`, `cancelled`), or the JSON of `needs`. |

Before it sends `github-token` anywhere, the CLI checks the `GITHUB_API_URL` that the runner provides. The URL must use https and carry no user information, query or fragment, and its host must be `api.github.com` or exactly the `github-enterprise-host` input. A GitHub Enterprise Server caller sets that input, for example `ghe.example.com`, and its `GITHUB_API_URL` is then accepted. Any other value fails the step with a fixed error before a request is made, so a step that exports a different `GITHUB_API_URL` cannot redirect the token.

Composite actions cannot read `vars`. The caller gates each step with `if: vars.PLANE_ENABLED == 'true'`.

Gate workflow, on `pull_request_target` only. It checks out nothing:

```yaml
on:
  pull_request_target:
    types: [opened, edited, synchronize, reopened, ready_for_review, closed]
permissions:
  statuses: write
  pull-requests: read
jobs:
  plane:
    if: vars.PLANE_ENABLED == 'true'
    runs-on: ubuntu-26.04
    steps:
      - uses: newdave/plane-toolchain/.github/actions/plane-pr-gate@<40-character-sha> # v0.6.0
        with:
          plane-api-key: ${{ secrets.PLANE_API_KEY }}
          mcp-url: https://mcp.plane.so/http/api-key/mcp
          workspace: example
          project: 00000000-0000-4000-8000-000000000001
          comment-source: example-github
```

Evidence step at the end of a same-repo CI job. It must not fail the job:

```yaml
      - if: always() && vars.PLANE_ENABLED == 'true'
        continue-on-error: true
        uses: newdave/plane-toolchain/.github/actions/plane-evidence@<40-character-sha> # v0.6.0
        with:
          plane-api-key: ${{ secrets.PLANE_API_KEY }}
          mcp-url: https://mcp.plane.so/http/api-key/mcp
          workspace: example
          project: 00000000-0000-4000-8000-000000000001
          comment-source: example-github
          label: ci
          needs: ${{ toJSON(needs) }}
```

The gate handles the actions `opened`, `edited`, `synchronize`, `reopened`, `ready_for_review` and `closed`, and skips any other action with a notice. GitHub starts `pull_request_target` workflows only for `opened`, `synchronize` and `reopened` unless the workflow lists more types, so a consumer workflow must list every action above. Without `ready_for_review` in that list, marking a draft pull request ready would not rerun the gate.

The maintenance exemption applies only to an open pull request that is not a draft. A draft or closed pull request that carries the maintenance marker is refused the exemption, so its status is `failure` until the pull request is ready and open. A merged or closed Renovate pull request that still carries the marker therefore receives a `failure` status on its head commit, and a draft one stays failed until someone marks it ready for review, which now reruns the gate.

The gate fails closed: a Plane or transport error posts a `failure` status that names the cause. Evidence never fails the caller: it skips PRs with no reference field, and reports other failures as a warning and a job-summary line. [ADR 0002](decisions/0002-github-pr-gate-and-evidence-events.md) records the event rules.

## Record commits on Plane tasks

`plane-commits.yml` comments on a Plane task each time a commit that names it reaches the default branch. Install it with the other examples, set `PLANE_COMMENT_SOURCE` in the file to a name for its comments, and set the variables and secret described above. The workflow also needs `PLANE_TOOLCHAIN_REF`.

Name tasks with a trailer at the end of the commit message, using the same field the pull request gate reads:

```text
feat(install): deploy the toolchain to the data directory

Plane-Tasks: PTC-247, PTC-250
```

Only this trailer counts. An ID in the subject, or inside a code fence or an HTML comment, is ignored. A commit with no trailer is skipped. A malformed trailer, such as an ID that does not match the pattern, skips that commit, reports its short SHA as a warning and leaves the other commits alone. If any referenced task does not exist in the configured project, the run writes nothing and names the missing ID.

Behaviour to rely on:

- The workflow runs only on `push` to the default branch. The command refuses any other event or ref, so the Plane key never reaches pull request code.
- It reads the commits a push added from the GitHub compare endpoint, up to 250 per push. A push of more than 250 commits fails with a warning, and none of its commits are recorded.
- Each comment is keyed by commit and task, so a rerun or a repeated delivery adds nothing. Commits pushed before you installed the workflow are not recorded.
- It never changes task state, so words such as `Closes` do nothing. A merged commit does not prove acceptance, so the task's owner moves it to Done. `plane-complete.yml` completes the release or deployment task after a verified deployment.
- A Plane outage or a bad trailer shows as a warning and a job-summary line. The step uses `continue-on-error`, so the run itself stays green and the merge is not marked failed.
- The concurrency group is the commit SHA. Do not change it to a shared group: GitHub would drop an older queued run, and with it the commits that push added.

If your repository squash-merges, set the default commit message to "Pull request title and description" so the `Plane-Tasks:` line from the pull request body becomes the commit trailer. [ADR 0008](decisions/0008-commit-evidence-on-default-branch-push.md) records the decision.

## Trust boundaries

Never pass Plane secrets to fork PR code. Do not add a PR head checkout, untrusted artifacts or shell interpolation of PR titles to these workflows. Write examples reject PR event contexts and require the default branch. If you add richer PR evidence, read GitHub metadata from trusted code and keep acceptance/status policy explicit. Preserve active work owned by another chat or person. The two composite actions above are the one exception to the `pull_request_target` refusal, under the rules in docs/decisions/0002-github-pr-gate-and-evidence-events.md.
