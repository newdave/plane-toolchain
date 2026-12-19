# Configuration
These verbs change configuration that the whole project shares, and the lifecycle verbs depend on the states and labels. Use them only when the owner asked for that change.

- `task`: state_show, label_show, state_create, state_update, state_delete, label_create, label_update, label_delete. The two delete verbs also need `destructive` true. `state_show` takes a name or UUID and `label_show` an exact name or UUID; they only read, so the switch does not apply to them.
- `project`: create (`name`, `identifier`, optional `description`), update (`name` or `description`), unarchive and update_features (any of `cycles`, `modules`, `views`, `pages` and `intakes`, each true or false). `project list`, `project show`, `project features` (each feature as true or false), `project members` and `project worklog_summary` are reads and need no switch.
- `module`: unarchive, which restores an archived module. `task unarchive` is not behind the switch.
- `intake`: accept, decline, snooze, duplicate and delete. Read `intake.md` first.

The writes work only while the owner has set `PLANE_AGENT_CONFIG_WRITES=true` in the ignored `config/local.env`. Only the owner sets the switch. When a verb is refused, report the refusal to the owner. When a result carries `warnings`, pass them on, because they name a lifecycle verb that the change affects.
