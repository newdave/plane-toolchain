# 0011: The facade's tool listing names actions; each tool's help action gives their arguments
- **Status:** Accepted
- **Date:** 2026-12-12
- **Task:** PTC-388
- **Extends:** 0007, which introduced the facade and its verb tools

## Context
The facade's `tools/list` result is loaded by many clients at the start of every session, whether or not the session uses Plane. Each tool description had grown to list every action with all of its arguments and rules. At revision `fbe74d1` the listing was 7,048 bytes as compact JSON, up from 5,889 bytes at `713f219`, and every new verb made it larger. Most sessions use a handful of actions, so most of those bytes paid for detail that was never read.

## Decision
1. Each verb tool's description gives a one-line purpose and the names of its actions, including `help`. It no longer lists arguments. The `raw` description names its parameters and says that `help` gives the rules.
2. Every tool accepts the action `help`. With `arguments` set to `{"action": "<name>"}` it returns that action's arguments and rules, together with the notes that apply to every action of the tool. With `{}`, or with no `arguments`, it returns every action of the tool; for `task` that is 4,707 bytes, so agents should ask for one action. The facade answers `help` itself, so it needs no connection and makes no request to Plane.
3. The per-action text lives in one table, `src/plane_toolchain/facade_help.py`. A test checks that the table has an entry for every verb in `verbs.ARGUMENTS` and that each entry names every argument the verb accepts, so a new verb or argument cannot ship without help.
4. The rules that guard against harm stay in the server instructions, which clients always load: destructive actions need `destructive` set to `true` and only on the owner's request, and configuration writes and intake triage are refused unless the owner set `PLANE_AGENT_CONFIG_WRITES=true`. The instructions also tell the agent to call `help` before it first uses an action.
5. An unknown action or an unsupported argument is refused with a message that ends with `see help`, so an agent that guessed wrongly is told where to look.
6. A test fails when the compact listing grows past 4,000 bytes.

## Guessed argument names

Session logs showed agents guessing the same names repeatedly, such as `description` for the
`markdown` of `task create` and `markdown` for the `body` of `comment add`. A guess that has only
one possible meaning for that verb is now taken as the real argument. Giving both names is refused,
so no value is silently dropped. For the same reason `limit`, which means `per_page` on `task list`, is refused together with `complete: true`, which reads every page. Any other unknown name is refused with a message that names it,
lists the arguments the verb accepts and, where the intent is clear, says what to do instead. The
table is in `src/plane_toolchain/argument_names.py` and is keyed by verb. Help and documentation
name only the real arguments.

## Consequences
- The listing is 3,188 bytes, 55 percent smaller than at `fbe74d1`.
- An agent that does not know an action's arguments makes one extra `help` call before it uses that action. The help for one action is between 118 and 564 bytes, so an agent that asks only for what it uses still sends and receives less than the full listing cost.
- An agent that guesses arguments without calling `help` is refused before any request to Plane, so a wrong guess costs a turn but never changes anything.
- The plane-tasks skill tells agents to call `help` before the first use of an action.
