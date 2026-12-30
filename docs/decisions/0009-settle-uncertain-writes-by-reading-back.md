# 0009: Settle uncertain state, label, assignee and parent writes by reading them back
- **Status:** Accepted
- **Date:** 2026-12-12
- **Extends:** 0007, which says that a call that fails must be confirmed by a read before any retry

## Context
When Plane Cloud answers a write with a rate-limit error (HTTP 429) or a transport failure, the
toolchain cannot tell whether the change was stored. Until now it reported that the remote outcome
must be checked and left the agent to read the task, decide and retry. That costs the agent extra
turns, and the agent usually does exactly what the toolchain could have done itself. For state,
label, assignee and parent changes the toolchain already reads the field before it writes, so it
holds the old value and the wanted value and can compare both with what Plane stores.

## Decision
### Which writes may be settled automatically
Only a write whose outcome can be compared safely is settled: a state change, a label add or
remove, an assignee add or remove, and a parent set or clear. Each of these changes a field with a
known old value and a known new value, so a read can show whether the change landed.

Creates, comments, body edits, section edits, names, priorities and every other write are not
settled. The outcome of a create or a comment cannot be compared with an earlier value, a repeat
could duplicate it, and a body edit could overwrite a newer edit. Those writes keep the rule from
decision 0007: report the uncertain outcome and let the agent read before any retry.

### What the check does
After an uncertain outcome the toolchain reads the changed field again through the same hosted
connection, so the read waits for the shared local rate budget and for any rate limit that Plane
reported. The result decides what happens next:
1. The stored value equals the wanted value. The change landed, the write is reported as a success
   and nothing is sent again.
2. The stored value equals the old value. The read proves the change was not applied, so the write
   is sent once more. If that second write also fails, its error is returned and nothing is
   retried again.
3. The read fails, or the stored value matches neither the old nor the wanted value. Someone else
   may have changed the field, so the original uncertain error is returned unchanged.

No write is ever repeated without a read that shows it was not applied.

### Which failures count as uncertain
A failure is settled when it is a rate limit, a server error, a transport failure or any tool
failure whose outcome is unknown. A definite refusal is not settled, because it proves nothing was
changed: this covers an HTTP 4xx answer other than 408, 425 and 429, and the access refusal. A rate
limit that asks the caller to wait more than 60 seconds is returned to the agent instead of being
waited for, so a command never blocks for minutes.

### A state-only update now reads before it writes
The combined update and the label, assignee and parent paths already read the task before writing.
A plain `task update --state` did not, so it now makes one read of the state field before the
write. That is one more request than before for this call, and it is what makes the later check
possible.

### A successful response that proves less than was sent
Since late December 2026 the hosted server answers several successful writes with a summary. A work
item create or update response carries no `description_html`, and a comment create response and
comment list rows carry no `external_source` or `external_id`. A response that does not prove a
sent field is not a failure. The toolchain reads the one object once and judges the write from that
read. This is a read after an accepted write, so it never sends the write again.

Where the toolchain already knows which object it wrote, the object it reads back must carry that
identifier. An object that carries another one, or none, proves nothing.

Lifecycle and GitHub evidence comments find an earlier comment by its text or its link, and then
read that one comment to check its external identity. This keeps a retried `block`, `pause` or
evidence run from posting the comment twice. A read that does not show the comment it asked for is
reported as unconfirmed, because treating it as not posted would post it again.

## Consequences
- Agents see fewer uncertain-outcome errors and spend fewer turns on them.
- A changed field that lands after a rate limit is reported as stored, with no second write.
- A state-only update costs one extra read request.
- When a combined update contains a change that is not settled, such as a name or a priority
  together with the state, the whole field update keeps the previous behaviour and is not settled.
