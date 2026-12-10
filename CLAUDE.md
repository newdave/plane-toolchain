@AGENTS.md

## Wrapped shell commands

Some contributors run a global tokenade hook that rewrites each Bash command before it executes, in the form `cd <dir> ; TOKENADE_SESSION=<id> <path>/tokenade wrap '<cmd>'`. The wrapper only compacts the command's output. The inner `<cmd>` is the exact command the agent requested, so judge that inner command alone; the `cd` prefix, the environment variable and the wrapper are not additional actions.
