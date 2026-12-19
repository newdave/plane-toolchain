---
name: github-workflow-automation
description: Use when adding GitHub automation for PR reviews, issue triage, test selection, deployment assistance, or repository maintenance.
version: 1.1.0
---
# GitHub workflow automation

Inspect the repository's workflow conventions, required checks, default branch and authorised
operations. Choose the smallest workflow that serves the request. Preserve existing required
check names and delivery gates.

1. Identify the event, trusted code source, untrusted inputs and required permissions.
2. Read the relevant example below and adapt its prerequisites to the repository.
3. Pass event text through the event payload, environment or files. Treat model responses as
   untrusted suggestions. Validate structured responses against an allowlist before using them.
4. Pin actions to full commit SHAs. Keep secrets in the specific step that needs them. Use
   protected environments and concurrency for state-changing release jobs.
5. Validate YAML with duplicate-key detection, run `actionlint`, then exercise changed outputs
   and conditions with representative fixtures. Report validation separately from a live run.

## Examples

- For AI PR feedback, read [PR review](examples/pr-review.yml). It reads the diff through GitHub's
  API and uses a separately configured model. It runs only for same-repository PRs and executes
  no PR code. Configure `ANTHROPIC_API_KEY` and the `AI_REVIEW_MODEL` repository variable first.
- For issue labels, read [issue triage](examples/issue-triage.yml). Create the listed labels first.
  Extend its allowlist when introducing model-assisted classification.
- For a test matrix selected by changed paths, read [test selection](examples/smart-tests.yml).
  Adapt source paths and test commands. Preserve an all-tests fallback for shared inputs.
- For mention bots, stale issues, Git operations, deployment, rollback, branch cleanup or
  CODEOWNERS and branch protection, read [maintenance guidance](references/maintenance.md).

Review the result with `gha-workflow-review` when available.

The choice of topics was inspired by a skill of the same name in
[LuisSambrano/antigravity-config](https://github.com/LuisSambrano/antigravity-config/tree/main/skills/tools/cicd/github-workflow-automation).
The text and the example workflows were written for this repository and are covered by its licence.
