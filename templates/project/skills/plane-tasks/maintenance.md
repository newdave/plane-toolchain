# Maintenance and raw
- `task`: repair removes the empty bullets and paragraphs that Plane's editor can add to a task description, and the whitespace between blocks that causes them. Run it when a read reports hidden empty list items. With `all` (project) or `every_project` (workspace) it lists every damaged task, and repairs them only when `apply` is true.
- `raw`: one hosted action that has no verb. It takes `tool`, `action` and `arguments`; for a hosted tool without actions, `action` is `read`. Pass sparse fields where the action supports them.

## Rules for raw
- It refuses an action that a verb covers and names the verb to use, including state, label and Intake writes.
- It refuses a call that would remove, hide, detach or replace stored data, or clear a field with `null`, unless `destructive` is true. Pass `destructive` only when the owner asked for that exact change. To add one label or assignee, use an additive action such as `manage_label` instead of sending the whole set.
- Write Markdown in `*_html` arguments; results return those fields as Markdown, such as `description` and `comment`. `full` set to true returns the untrimmed hosted result.
