---
name: plan-first
description: Use before multi-file or risky changes. Produce a short, checkable plan and confirm scope before editing.
version: 1.0.2
---
# Plan first

For work touching several files, shared interfaces, data or infrastructure:

1. Restate the goal and what is out of scope.
2. List the files to change and the order.
3. Name the verification for each step (test, command, observable result).
4. Call out irreversible or shared-state steps and how to roll each back.
5. Ask only the questions whose answers change the plan.

Keep the plan under a screen. Update it when reality differs instead of quietly diverging.
