# GitHub maintenance recipes

## Reviews and mention bots

Use the PR review example for bounded, advisory feedback. A diff can contain prompt injection.
Keep the model isolated from tools, credentials and approval decisions. Filter file names in
code and retrieve bounded file contents through the API when more context is necessary.
Treat large diffs as a request for scoped review. Never infer test success from model output.

For a mention bot, use `issue_comment` on the default branch. Check the author's current
repository permission through the API, then accept an allowlist such as `explain`, `review`,
`test` or `docs`. Read comment text from the event payload. Send suggestions as comments.
Resolve PR numbers from the payload and fetch context through GitHub's API without checking
out the PR. Separate commands that mutate branches into explicitly authorised workflows.

## Issue analysis and stale issues

For AI issue analysis, request a bounded object containing a category, summary and missing
reproduction information. Validate categories and labels against repository-owned allowlists.
Treat suggested assignees and severity as proposals. Avoid duplicate comments by updating a
known bot comment. The simple triage example uses deterministic title prefixes.

Use `actions/stale` only when requested, pin its verified full SHA, and scope `issues: write`
and `pull-requests: write` to its job. Choose inactivity and closure windows explicitly. Exempt
security, active work and pinned issues. Test with a small operation limit and inspect output
before allowing automatic closure.

## Test selection

Adapt the selected-tests example to the repository's actual dependency graph. Include shared
libraries, lockfiles, workflow files, toolchain versions, build settings and tests themselves.
Route an unknown path to all tests. Emit compact JSON with `jq -c` or `jq -Rsc`, deduplicate
suites, and pass the resulting array to `fromJSON`. Preserve all required checks even when
paths permit skipping work. PR test jobs receive no deployment secrets or writable checkout
credentials. Use a disposable runner for untrusted PR builds.

## Deployments and rollback

Keep AI risk assessments advisory. Deterministic acceptance checks and a protected production
environment control deployment. Use the repository's existing release workflow, immutable
artifact digest and explicit deployment approval. Serialize operations for each environment.
Grant cloud credentials only in the deployment job, preferably through short-lived identity.
Verify the deployed version and health before reporting success.

A rollback selects an artifact from recorded successful deployments with health evidence.
The newest tag alone does not establish a stable deployment. Reuse the protected environment
and concurrency group, check artifact compatibility with current data, and verify health after
rollback. Send an external notification only when the user has authorised that destination.

## Rebase and cherry-pick

Read the repository's protected branches and merge policy first. Do an authorised rebase or
cherry-pick in an isolated worktree and use argv-based subprocess calls for user-supplied refs.
Validate refs with Git, preserve the original branch and report conflicts for review. Run the
relevant gates after any resolution. Open a PR when requested. A comment command does not
itself grant permission to rewrite a branch. Force-with-lease still needs explicit authority.

## Branch cleanup

List candidates using machine-readable timestamps, merge ancestry and open PR data. Preserve
default, protected, active and unmerged branches. Produce a reviewable candidate list before
any authorised deletion. Avoid creating duplicate housekeeping issues on every schedule.

## CODEOWNERS and branch protection

Use actual team names and verify their repository access. CODEOWNERS uses the last matching
pattern. Include workflow, infrastructure and authentication owners where applicable.
Discover the default branch, current rulesets and required checks before proposing protection
changes. Preserve existing restrictions and select the merge methods the repository supports.
Apply an owner-approved configuration and reread it through the API. Keep review feedback
checks advisory unless the owner explicitly selects them as required checks.
