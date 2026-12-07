---
name: tdd-loop
description: Use when implementing a feature or bug fix test-first. Red, green, refactor in small steps.
version: 1.0.2
---
# TDD loop

1. **Red:** write one small test for the next behaviour. Run it and watch it fail for the
   expected reason.
2. **Green:** write the least code that makes it pass. Run the test.
3. **Refactor:** tidy with all tests green. Run the suite.
4. Repeat. Commit at green when the repository's rules allow it.

Test observable behaviour, not implementation details. If a test passes before the code
exists, the test is wrong. Do not write production code without a failing test asking for it.
