---
name: gha-workflow-review
description: Use when adding or changing GitHub Actions workflows. Reviews permissions, pinning, secrets exposure and deploy gates.
version: 1.0.2
---
# GitHub Actions workflow review

- **Permissions:** top-level `permissions:` is least-privilege; `id-token: write` only on
  jobs that assume a cloud role.
- **Pinning:** third-party actions pinned to a full commit SHA.
- **Triggers:** `pull_request_target` and `workflow_run` never check out and run
  untrusted code with secrets.
- **Secrets:** not echoed, not passed to forks, not interpolated into `run:` via
  `${{ }}` (use `env:`).
- **Deploy gates:** apply/deploy jobs use protected environments and run from the
  reviewed commit; plan and apply use the same artifact.
- **Concurrency:** state-mutating jobs have a `concurrency` group.

Validate with `actionlint` when available and report what was not checked.
