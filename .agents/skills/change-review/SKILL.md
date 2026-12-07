---
name: change-review
description: Use before committing or opening a pull request. Self-review the staged diff for correctness, scope and leaked secrets.
version: 1.0.2
---
# Change review

Review `git diff --staged` (or the branch diff) as if someone else wrote it.

- **Scope:** every hunk serves the stated task. Remove drive-by edits and debug output.
- **Correctness:** error paths, empty/None inputs, boundaries, concurrency, cleanup.
- **Safety:** no credentials, tokens, private paths or generated state staged.
- **Compatibility:** public interfaces, config formats and migrations still work.
- **Tests:** changed behaviour has a test that would fail without the change.
- **Repository rules:** AGENTS.md / CLAUDE.md conventions are followed.

Report findings ordered by severity with file and line. Fix what is in scope; list the
rest instead of silently expanding the change. Preserve unrelated user work.
