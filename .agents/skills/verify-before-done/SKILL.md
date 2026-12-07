---
name: verify-before-done
description: Use before claiming work is complete, fixed or passing. Requires running the real check and quoting its result.
version: 1.0.2
---
# Verify before done

Before saying something works, is fixed, or passes:

1. Name the command or observation that would prove the claim.
2. Run it now, in this session. Earlier runs and "should work" do not count.
3. Read the whole result, including exit status and warnings.
4. Report what you ran and what it showed. If it failed, say so and show the failing output.

If a check cannot be run here (no network, no credentials, wrong platform), say exactly
which check was skipped and why, and do not describe the work as verified.

Never weaken, skip or delete a test to obtain a pass.
