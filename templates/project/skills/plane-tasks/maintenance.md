# Maintenance and raw
- `task`: repair removes the empty bullets and paragraphs that Plane's editor can add to a task description, and the whitespace between blocks that causes them. Run it when a read reports hidden empty list items. With `all` (project) or `every_project` (workspace) it lists every damaged task, and repairs them only when `apply` is true.
- `task`: types lists the project's work item types, history lists one task's changes with the actor's name, and pql returns the PQL syntax reference (`detail` brief or full). They are reads, so use them, not `raw`.
- `raw`: one hosted action that has no verb. It takes `tool`, `action` and `arguments`; for a hosted tool without actions, `action` is `read`. Pass sparse fields where the action supports them.

## Rules for raw
- It refuses an action that a verb covers and names the verb to use, including state, label and Intake writes.
- It refuses a call that would remove, hide, detach or replace stored data, or clear a field with `null`, unless `destructive` is true. Pass `destructive` only when the owner asked for that exact change. To add one label or assignee, use an additive action such as `manage_label` instead of sending the whole set.
- Write Markdown in `*_html` arguments; results return those fields as Markdown, such as `description` and `comment`. `full` set to true returns the untrimmed hosted result.
- `raw` verifies every `create` and `update` whose hosted tool documents a `retrieve` action, such as `workitem`, `module`, `cycle`, `page` and `workitem_comment` updates, like a verb: the result holds the identity and the confirmed fields, and a value the read does not confirm is an error. Every other `raw` write, including `manage_label`, `manage_assignee` and `manage_workitems`, is unverified and returns the hosted answer, so read the result before relying on it.
