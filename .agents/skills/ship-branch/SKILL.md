---
name: ship-branch
description: Use when asked to commit, push, open a pull request, ship a branch, or merge an authorised pull request.
version: 1.2.0
---
# Ship branch

Determine the requested delivery stage before changing Git state. Repository instructions and
existing session authorisation govern every stage. An edit request authorises edits and checks.
A skill invocation supplies workflow guidance, not permission for extra delivery stages.

## Delivery boundary

| Request | Last authorised stage |
| --- | --- |
| Edit or fix code | Verified working-tree changes |
| Commit | Local commit |
| Push, or commit and push | Remote feature branch |
| Create PR, or ship | Open pull request |
| Merge a named PR, or explicitly merge completed work | Merge, subject to repository policy |

An explicit session instruction can set a different boundary. Honour narrower limits such as
"push only" or "do not merge". A human-only merge policy keeps the result at an open PR.
Clarify genuinely conflicting instructions before the affected action. Finishing one stage
never authorises the next stage automatically.

## Prepare

1. Read repository instructions and inspect branch, worktree, status and diff. Preserve unrelated
   work and credentials. Resolve the intended remote and base branch from the existing PR,
   task instructions or remote default branch. Use `git symbolic-ref refs/remotes/<remote>/HEAD`
   when available, or `gh repo view --json defaultBranchRef` for a GitHub repository.
2. Discover checks from repository instructions, task acceptance criteria, package scripts and
   CI configuration. Run required checks with the repository's pinned tools. Keep hooks enabled.
3. If a commit is authorised, inspect every intended file and stage explicit paths. For a
   "commit all" request, inspect all changes and follow repository staging rules. Review
   `git status --short` and `git diff --cached` before committing. Use repository commit
   conventions and omit AI attribution. If hooks rewrite files, inspect and restage them.

## Push and pull request

Continue here only when the delivery boundary includes this stage.

- Push the feature branch to the intended remote with an explicit branch destination. Never
  force-push or push directly to a protected or default branch.
- Reuse the open PR for the same head and base. Otherwise create one with the resolved base,
  the repository's PR template and required task references. Include changes and verification.
- A failed check stops delivery at that boundary. Fix an in-scope failure and rerun its check,
  or report the blocker. A pending check requires waiting before an authorised merge.

## Merge and checkout updates

Merge only when the user authorised it and repository policy permits agent merging. Resolve
allowed merge methods from repository settings and local policy. Use the prescribed method,
or the sole allowed method. If several remain and the repository defines no preference, ask
which method to use. Check required checks, review requirements and the current head SHA.
Merge only the verified head and confirm the PR state and merge commit afterwards.

Update or switch the user's main checkout only when that checkout change is authorised.
Use `git worktree list` to locate it and inspect its status first. Preserve a dirty checkout.
Use a native worktree-exit tool only when the current host provides one. With a clean,
authorised checkout, switch to the resolved base and pull with `--ff-only`. A divergent pull
requires reporting the blocker. Never stash or reset user work to complete this workflow.

## Report

State the stage reached, checks, commit or PR link, and any remaining blocker. Include branch
or checkout changes only when they occurred. At the requested boundary, stop.
