# GitHub Actions integration

The example workflows in `examples/github/` let GitHub Actions read from and write to Plane. This chapter covers them, the two composite actions that gate pull requests and record CI evidence, and the variables and secret they need. The examples call the hosted Plane MCP server with the same authentication and permission checks as interactive clients. They are stored outside `.github/workflows/`, so nothing runs until you install them.

| Example | Trigger | Plane effect |
| --- | --- | --- |
| `plane-check.yml` | Manual dispatch | Retrieves the configured project; no writes |
| `plane-comment.yml` | Manual dispatch on the default branch | Appends a workflow-run link to an explicit work item |
| `plane-complete.yml` | Reusable workflow called after a verified deployment | Appends evidence, then completes the task that owns the release or deployment |
| `plane-commits.yml` | Push to the default branch | Comments on each task named by a `Plane-Tasks:` trailer in a pushed commit; no state change |

The examples never mark a code-change task Done. The agent or person who commits a change moves its task to Done once its acceptance is met, and links it to the open task for the next release or deployment. `plane-complete.yml` completes that release or deployment task after the deployment is verified. A release can contain several tasks, so adapt the task selection to your release process. Do not guess it from pull request titles.

## Configure a consuming repository

Set these GitHub Actions repository variables before you run an example:

| Variable | Value |
| --- | --- |
| `PLANE_ENABLED` | `true` to allow the example jobs |
| `PLANE_TOOLCHAIN_REF` | Reviewed full 40-character commit SHA from this repository |
| `PLANE_MCP_URL` | Hosted HTTPS streamable HTTP endpoint; on Plane Cloud this is `https://mcp.plane.so/http/api-key/mcp` |
| `PLANE_WORKSPACE` | Workspace slug |
| `PLANE_PROJECT` | Project UUID |
| `PLANE_DONE_STATE_ID` | UUID of that project's completed state; completion example only |

Store `PLANE_API_KEY` as an Actions secret. Use a dedicated Plane identity that has only the project access your automation needs. GitHub-hosted runners must be able to reach the endpoint; if they cannot, use a trusted runner that can. Publishing these examples configured no credentials or repository variables.

Each workflow checks that `PLANE_TOOLCHAIN_REF` is a full SHA before it fetches anything. It then fetches that exact revision into `.plane-toolchain` and installs the dependencies from that revision's lockfile. The workflows never run pull request code. They grant only `contents: read` on GitHub, and Plane writes use the separate Plane key.

## Pinning a release

Releases come from release-please (see [Releases](../CONTRIBUTING.md#releases-and-the-release-dry-run)). Each tagged release (`v0.x.y`, listed in `CHANGELOG.md` and on the [releases page](https://github.com/newdave/plane-toolchain/releases)) names its commit in the release notes as `Pin: <sha>`. Set `PLANE_TOOLCHAIN_REF` to that full 40-character commit SHA and not to the tag, because a tag can move and a SHA cannot.

Renovate keeps the `uses:` action SHAs in your workflows current, but it cannot track `PLANE_TOOLCHAIN_REF`. Update that variable by hand to the `Pin:` SHA of the release you have reviewed.

## Trusted events and failed preconditions

The two write examples, `plane-comment.yml` and `plane-complete.yml`, start with a `preconditions` job that holds no secret. The write job lists it under `needs:`, so a refused run fails visibly, in red and with an `::error::` message, and does not show as a skipped job that reports success. The job fails unless `PLANE_ENABLED` is `true`, the event is on the allow-list and the ref is the default branch. The completion example also fails unless `deployment_verified` is `true`.

The allowed events are `workflow_dispatch`, `push` and `schedule`. Everything else is refused, including `release` (its runs use a tag ref, so the default-branch check can never pass), `pull_request`, `pull_request_target`, `issue_comment`, `workflow_run` and `pull_request_review`. In a reusable workflow `github.event_name` is the event of the calling workflow, so the allow-list checks the caller. `examples/github/plane_event.py` repeats the allow-list from `GITHUB_EVENT_NAME` and fails closed when that variable is missing.

Before it writes, the script reads the task's comments to find one that already links the same workflow run, so running a workflow again does not post the evidence twice. If it cannot read the comments to the end, it stops with an error and creates no comment.

Jobs that hold `PLANE_API_KEY` install with `uv sync --locked --no-dev`. The workflows bootstrap uv itself with `pip install --require-hashes` from `examples/github/uv-requirements.txt`. When you bump uv, regenerate the hashes from the PyPI release files.

## Install or remove the examples

Run these tasks from this checkout. They install the examples into a target checkout and remove them again, using a receipt to track what they placed:

```sh
mise run owner:github-examples:apply -- /path/to/your/checkout
mise run owner:github-examples:revert -- /path/to/your/checkout
```

Apply refuses to overwrite an existing workflow file and refuses any symlink under `.github` or `.agent-state`. Pass `--force` to overwrite files that already exist. The earlier content is kept in `.agent-state/plane-toolchain/replaced/`, and revert restores it. Apply writes every file name to the receipt `.agent-state/plane-toolchain/workflows.json` before it places any file, so you can finish an interrupted apply by running apply again or undo it with revert. If this checkout ships different examples from the ones the receipt records, apply stops and asks you to revert and apply again. Revert removes only files that still match the receipt and refuses to remove a file you have changed. Review the installed workflow files and commit them in the consuming repository. Setup does not install any example.

After installing, run **Check Plane MCP** from the Actions tab. Then run **Record Plane evidence** from the default branch with the UUID of a work item in the configured project. Each new workflow run appends a comment. Running the same workflow run again finds its own comment (and, for completion, the state it already set) and repeats neither. The workflows do not retry a failed write, so check Plane before you run one again.

## Set the Plane variables and secret

Three owner tasks set, remove and report the variables `PLANE_ENABLED`, `PLANE_MCP_URL`, `PLANE_WORKSPACE` and `PLANE_PROJECT`, and the `PLANE_API_KEY` secret. They do not set `PLANE_TOOLCHAIN_REF` or `PLANE_DONE_STATE_ID`; set those yourself in the repository settings. The tasks need an authenticated `gh` and admin access to the repository. `REPO` is `[HOST[:PORT]/]OWNER/REPO`, and a GitHub Enterprise host keeps its port. A value that starts with `-` is refused.

```sh
export PLANE_MCP_URL=... PLANE_WORKSPACE=... PLANE_PROJECT=<uuid> PLANE_API_KEY=...
mise run owner:github-config:apply -- /path/to/your/checkout OWNER/REPO
mise run owner:github-config:check -- OWNER/REPO
mise run owner:github-config:revert -- /path/to/your/checkout
```

The tasks validate the values as the session settings do: `PLANE_PROJECT` must be a UUID and `PLANE_MCP_URL` must be HTTPS. Apply sets `PLANE_ENABLED` to `true`. The API key comes from the environment only and goes to `gh secret set` on stdin, never through argv, a file or output. `gh` runs without `PLANE_API_KEY` in its own environment.

Always pass `REPO` explicitly. The tasks never use `gh repo set-default`, so a fork checkout whose default points at the upstream repository cannot send the variables or key there by accident. Confirm the repository name before you run apply, because the key goes to that repository.

### The receipt

Apply never overwrites your configuration. It refuses a name that already exists and was not set by an earlier apply, and it refuses an owned variable whose value you have edited since. It records the names it sets, with a hash of each variable value, in `.agent-state/plane-toolchain/github-config.json` in the checkout. That directory holds its own `.gitignore` (`*`) because the receipt names the repository. The same `.gitignore` covers the github-examples receipt, and revert leaves it in place. A symlinked `.gitignore` is refused.

The receipt is written before anything is set, including the secret. That order is safe because apply refuses a secret it did not set. It also lets you finish an interrupted apply by running apply again, or undo it with revert. Revert removes only what the receipt lists and refuses a variable whose value changed since apply. `check` prints which variables exist and whether the secret is `secret: set` or `secret: missing`. It never prints a value.

The receipt also records the update time that GitHub reports for the secret (`gh secret list` shows it as `updatedAt`), never the value. If the owner rotates `PLANE_API_KEY` in GitHub after apply, a later apply and revert both see a different update time. They refuse and leave the secret alone, because they cannot tell your new key from the one apply set. A receipt with no recorded update time is refused in the same way, whether it comes from an apply interrupted after the secret was set or from an older version of the script. Pass `--force-secret` to apply or revert to overwrite or delete the secret anyway:

```sh
mise run owner:github-config:revert -- /path/to/your/checkout --force-secret
```

One narrow window remains. If the first apply stops before `gh secret set` succeeds, the receipt already claims the secret. If someone then creates their own `PLANE_API_KEY` secret, a later apply or revert refuses it until you pass `--force-secret`. Run apply again straight after an interrupted one.

## Call completion after deployment

Add a caller job only after your existing deploy job has verified both the deployed revision and the service health. This fragment assumes the deploy job emits a `verified` output set to the string `true` only after those checks pass:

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

`RELEASE_WORKITEM_ID` identifies one approved release task. To cover several tasks, map the verified release scope to task UUIDs explicitly before you adapt the example. The boolean is a caller assertion, and the reusable workflow cannot prove your deployment independently.

The driver retrieves the task in the configured project and checks that the target state belongs to the completed group. It posts the evidence comment and reads it back, then updates the state and reads that back too. If the comment cannot be verified, it stops before the state change. An uncertain remote write fails the job without a retry. GitHub concurrency limits overlapping invocations for one task, but it is not a transaction with Plane and does not coordinate other clients.

## Composite actions: PR gate and evidence

Two composite actions tie pull requests to Plane tasks. `plane-pr-gate` posts the `Plane task references` status from the `Plane-Tasks` field in the pull request body, which by default holds one to three IDs. `plane-evidence` comments CI and build results on those tasks. Both write comments and a status only. They never change a task's state and never record deployed health.

Each ID is the task's Plane identifier: the project's short identifier, a hyphen and the task's number, for example `ABC-12`. An ID resolves only in the project that the `project` input names, so an ID with another project's identifier fails the gate as a missing task without any lookup. The gate and the evidence commands read each distinct ID with one hosted retrieve by identifier, which asks Plane only for the task's id, number and project. They never page through the project, so the number of requests follows the number of IDs you reference and not the number of tasks the project holds. A task that does not exist, or that belongs to another project, fails closed as a missing task before any comment is written. Tasks need no other setup.

Pin each action to a full 40-character commit SHA, copied from the `Pin:` line of the release notes. A tag or branch is not accepted. The actions run with your Plane key.

### Inputs

| Input | Default | Used by | Meaning |
|---|---|---|---|
| `plane-api-key` | none | both | Dedicated bot key. Required for the gate. May be empty for evidence, which then skips. |
| `mcp-url` | none | both | Plane MCP endpoint. Required. |
| `workspace` | none | both | Workspace slug. Required. |
| `project` | none | both | Project UUID the references resolve in, not the short identifier such as `ABC`. Resolve it with the authenticated MCP project tool (see [configuration](configuration.md)). Required. |
| `comment-source` | none | both | Name that marks the comments the action writes, so that a rerun does not post them twice. Required. |
| `github-token` | `github.token` | both | Token for GitHub API reads and the gate's status write. |
| `github-enterprise-host` | empty | both | Host, and port if any, of a GitHub Enterprise Server that may receive `github-token`. Empty allows only `api.github.com`. |
| `references-field` | `Plane-Tasks` | both | Pull request body field that lists task IDs. |
| `references-pattern` | `[A-Z][A-Z0-9]*-\d+[A-Z]?` | both | Pattern each ID must match. |
| `references-min`, `references-max` | `1`, `3` | both | Bounds on the ID count. One to three is the default only. The gate's error names the bounds you configured, for example `Plane-Tasks requires 2 to 5 stable task IDs`. |
| `maintenance-field` | empty (off) | both | Field that carries the maintenance value. Empty turns the exemption off. |
| `maintenance-value` | `dependency-update` | both | Value that marks a maintenance pull request. |
| `maintenance-author`, `maintenance-title-prefix`, `maintenance-branch-prefix`, `maintenance-base` | empty | both | Conditions a maintenance pull request must meet. |
| `maintenance-allowed-files` | empty | both | Newline-separated list of files a maintenance pull request may change. |
| `label` | `github.workflow` | evidence | Label in the comment. |
| `conclusion`, `needs` | empty | evidence | Set exactly one: a result (`success`, `failure` or `cancelled`), or the JSON of `needs`. |

Before it sends `github-token` anywhere, the command checks the `GITHUB_API_URL` that the runner provides. The URL must use https and carry no user information, query or fragment, and its host must be `api.github.com` or exactly the `github-enterprise-host` input. A GitHub Enterprise Server caller sets that input, for example `ghe.example.com`, and its `GITHUB_API_URL` is then accepted. Any other value fails the step with a fixed error before a request is made, so a step that exports a different `GITHUB_API_URL` cannot redirect the token.

Composite actions cannot read `vars`. The caller gates each step with `if: vars.PLANE_ENABLED == 'true'`.

### Gate workflow

The gate runs on `pull_request_target` only and checks out nothing. Replace `<40-character-sha>` with the `Pin:` SHA and `vX.Y.Z` with the release it belongs to:

```yaml
on:
  pull_request_target:
    types: [opened, edited, synchronize, reopened, ready_for_review, converted_to_draft, closed]
permissions:
  statuses: write
  pull-requests: read
jobs:
  plane:
    if: vars.PLANE_ENABLED == 'true'
    runs-on: ubuntu-26.04
    steps:
      - uses: newdave/plane-toolchain/.github/actions/plane-pr-gate@<40-character-sha> # vX.Y.Z
        with:
          plane-api-key: ${{ secrets.PLANE_API_KEY }}
          mcp-url: https://mcp.plane.so/http/api-key/mcp
          workspace: example
          project: 00000000-0000-4000-8000-000000000001
          comment-source: example-github
```

The gate handles the actions `opened`, `edited`, `synchronize`, `reopened`, `ready_for_review`, `converted_to_draft` and `closed`, and skips any other action with a notice. GitHub starts `pull_request_target` workflows only for `opened`, `synchronize` and `reopened` unless the workflow lists more types, so a consumer workflow must list every action above. Without `ready_for_review` in that list, marking a draft pull request ready does not rerun the gate, and without `converted_to_draft` a pull request that passed through the maintenance exemption keeps its `success` status after it becomes a draft.

The gate evaluates the pull request and posts the status again for every one of these actions, including an edit that changes only the title or the base branch, because the maintenance exemption depends on both. Evidence comments follow a separate rule, so a new evaluation does not repeat a comment: an edit adds one only when it changes the reference field or the maintenance marker in the body, and a conversion to draft adds none.

GitHub attaches a commit status to the commit and not to the pull request. When two open pull requests have the same head commit, they share one `Plane task references` status, and the most recent evaluation decides it for both. The gate does not try to separate them. Give each pull request its own head commit when the status is a required check.

The maintenance exemption applies only to an open pull request that is not a draft. A draft or closed pull request that carries the maintenance marker is refused the exemption, so its status is `failure` until the pull request is ready and open. A merged or closed Renovate pull request that still carries the marker therefore gets a `failure` status on its head commit, and a draft one stays failed until someone marks it ready for review, which reruns the gate.

The gate fails closed. A Plane or transport error posts a `failure` status that names the cause. [Decision 0002](decisions/0002-github-pr-gate-and-evidence-events.md) records the event rules.

### Evidence step

Add the evidence step at the end of a same-repository CI job. It must not fail the job, so it sets `continue-on-error`:

```yaml
      - if: always() && vars.PLANE_ENABLED == 'true'
        continue-on-error: true
        uses: newdave/plane-toolchain/.github/actions/plane-evidence@<40-character-sha> # vX.Y.Z
        with:
          plane-api-key: ${{ secrets.PLANE_API_KEY }}
          mcp-url: https://mcp.plane.so/http/api-key/mcp
          workspace: example
          project: 00000000-0000-4000-8000-000000000001
          comment-source: example-github
          label: ci
          needs: ${{ toJSON(needs) }}
```

Evidence never fails the caller. It skips pull requests that have no reference field, and it reports any other failure as a warning and a job-summary line.

## Record commits on Plane tasks

`plane-commits.yml` comments on a Plane task each time a commit that names it reaches the default branch. Install it with the other examples and set `PLANE_COMMENT_SOURCE` in the file to a name for its comments. The file lists `main` under `on.push.branches`, so change that if your default branch has another name. The workflow reads the variables and secret described above and also needs `PLANE_TOOLCHAIN_REF`.

Name tasks with a trailer at the end of the commit message. The trailer uses the same field the pull request gate reads:

```text
feat(install): deploy the toolchain to the data directory

Plane-Tasks: ABC-247, ABC-250
```

Only this trailer counts. An ID in the subject, or inside a code fence or an HTML comment, is ignored. A commit with no trailer is skipped. A malformed trailer, such as an ID that does not match the pattern, skips that commit, reports its short SHA as a warning and leaves the other commits alone. If any referenced task does not exist in the configured project, the run writes nothing and names the missing ID.

The workflow behaves as follows:

- It runs only on `push` to the default branch. The command refuses any other event or ref, so the Plane key never reaches pull request code.
- It reads the commits a push added from the GitHub compare endpoint, up to 250 per push. A push of more than 250 commits fails with a warning, and none of its commits are recorded.
- Each comment is keyed by commit and task, so a rerun or a repeated delivery adds nothing. Commits pushed before you installed the workflow are not recorded.
- It never changes task state, so words such as `Closes` do nothing. A merged commit does not prove acceptance, so the task's owner moves it to Done. `plane-complete.yml` completes the release or deployment task after a verified deployment.
- A Plane outage or a bad trailer shows as a warning and a job-summary line. The step uses `continue-on-error`, so the run stays green and the merge is not marked failed.
- The concurrency group is the commit SHA. Do not change it to a shared group, because GitHub would drop an older queued run and, with it, the commits that push added.

If your repository squash-merges, set the default commit message to "Pull request title and description" so that the `Plane-Tasks:` line from the pull request body becomes the commit trailer. [Decision 0008](decisions/0008-commit-evidence-on-default-branch-push.md) records this behaviour.

## Trust boundaries

Never pass Plane secrets to code from fork pull requests. Do not add a pull request head checkout, untrusted artefacts or shell interpolation of pull request titles to these workflows. The write examples reject pull request event contexts and require the default branch. If you add richer pull request evidence, read the GitHub metadata from trusted code and keep the acceptance and status policy explicit. Preserve active work that another chat or person owns.

The pull request gate is the one exception to the `pull_request_target` refusal. It runs only on that event and checks out nothing. The evidence action refuses the event. The rules for both are in `docs/decisions/0002-github-pr-gate-and-evidence-events.md`.
