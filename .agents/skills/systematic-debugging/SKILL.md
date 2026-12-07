---
name: systematic-debugging
description: Use when a bug, test failure or unexpected behaviour appears. Find the root cause with evidence before changing code.
version: 1.0.2
---
# Systematic debugging

1. **Reproduce.** Get one command that fails reliably. Record the exact error.
2. **Locate.** Read the error and trace backwards to the first wrong value. Check what
   changed recently (`git log`, `git diff`) before theorising.
3. **Hypothesise.** State one cause and the observation that would confirm or refute it.
4. **Test the hypothesis** with the smallest probe (a log line, an assertion, a bisect).
   Change one thing at a time.
5. **Fix the cause**, not the symptom. Add or adjust a test that fails without the fix.
6. **Confirm** with the original reproduction.

Stop and reassess after three failed fixes: the model of the problem is wrong.
Do not stack speculative changes; revert probes that did not help.
