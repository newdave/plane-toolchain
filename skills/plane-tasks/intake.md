# Intake
Put unapproved or discovered scope in Intake with `intake add`. Intake is not approval; do not start the work. Owner-approved work goes to Backlog.

- `intake add` takes `name`, `priority` and `markdown` in the layout from `layout.md`. Record the problem, evidence and proposed outcome.
- `intake add` refuses when a task or a pending Intake item has a matching name, and it names the match. Read the match first, and pass `force` set to true only when the request really differs.
- `intake list` reads the queue, optionally filtered by `status` (`pending`, `declined`, `snoozed`, `accepted` or `duplicate`). `intake show` reads one item with the same references that `task` takes.
- `intake accept`, `intake decline`, `intake snooze` (with `until` as `YYYY-MM-DD`) and `intake duplicate` (with `of`, another task in the project) triage an item. Use them only when the owner asked for that triage. They need the owner's switch described in `config.md`.
- `intake delete` removes an item and takes `ref` and `destructive` set to true. Use it only when the owner asked for that exact removal. It needs the same switch, reads the item again afterwards, and reports `deleted` or `already absent`.
