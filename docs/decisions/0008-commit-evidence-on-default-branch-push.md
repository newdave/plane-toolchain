# 0008: Commit evidence from default-branch pushes

- **Status:** Accepted
- **Date:** 2026-12-08
- **Extends:** 0002, which sets the trusted events for the GitHub integration

## Context

Teams want a Plane task to show which commits reached the default branch. The pull request gate
and the CI evidence action already cover pull requests and checks, but nothing reads commit
messages. Decision 0002 limits the events that may hold the Plane key and says a change to those
rules needs a new record. This record adds one event and one rule for reading commit text.

## Decision

### A commit names tasks only through a trailer

A commit references Plane tasks with a `Plane-Tasks:` line, the same field, pattern and bounds
(one to three IDs by default) that the pull request gate reads from a PR body. A task ID that
appears anywhere else in the message, such as the subject line, grants nothing. This keeps one
convention for pull requests and commits, and it avoids matches on text such as `CVE-2026-1`.
A malformed field is reported and that commit is skipped. It does not stop the other commits in
the push.

### The workflow runs on `push` to the default branch only

The `plane-commits.yml` example runs on `push`, and the command refuses every other event and every
other ref. Only code that was already reviewed and merged holds the Plane key. It never runs on
`pull_request`, `pull_request_target` or a fork. The workflow checks out only the pinned toolchain
revision, never the pushed code, and grants `contents: read`.

### Commit text is data

The command reads commits from the GitHub compare endpoint with `github.token`. It does not use the
`commits` list in the event payload, which GitHub truncates. For a push that creates the default
branch it reads the single head commit. The message is never placed in a shell command. It is
escaped as HTML before it becomes a comment.

### Comments only

A commit adds one comment per task, keyed by the commit SHA and the task. A replay finds the
comment and writes nothing. The command never changes task state, assignees or labels. A merged
commit is neither a deployed one nor an accepted one, so keywords such as `Closes PTC-1` are not
supported. Completion stays with the deployment workflow in `plane-complete.yml`.

### A failed record never fails the merge

The example step uses `continue-on-error`, and the command reports a warning and a job summary
line. It resolves every referenced task before it writes any comment, so an unknown ID writes
nothing. Each referenced task is read by its own identifier, never by listing the project.

## Consequences

- A repository that adopts the example accepts `push` as a second trusted event for evidence.
  Its squash-merge setting must keep the trailer in the commit message (use the pull request
  title and description).
- Commits that landed before the workflow was installed are not recorded.
- A project that wants a "merged" task state needs its own decision record.
