# Removal
Archive, delete, unlink and detach verbs lose or hide stored data. Use one only when the owner asked for that exact change. Each one that takes `destructive` needs it set to true.

- `task`: archive, delete (both need `destructive` true), archived and unarchive. `task archived` lists archived tasks in the shape of `task list`, because `task show` cannot read an archived task. `task unarchive` restores one and needs no `destructive` flag. Archive suits a completed or cancelled task and is the less destructive choice. `task archive` accepts only a task whose state is in the completed or cancelled group and confirms through the archived list. `task delete` refuses an archived task, which must be unarchived first. Both return what the follow-up read showed.
- `page`: archive, delete, unlink.
- `comment`: delete (needs `destructive` true).
- `relation`: delete (needs `destructive` true).
- `project`: archive (needs `destructive` true), not behind the owner's switch, so use it only when the owner asks for that exact change. Project delete has no verb and stays available only through `raw`.
- `module`: archive, delete (both need `destructive` true), unarchive. `module list` takes `archived` true for archived modules, and `module show` finds an archived module by itself. `module unarchive` is behind the owner's switch described in `config.md`. `module archive` takes completed or cancelled modules only. `module delete` is refused for an archived module, which must be unarchived first, and it keeps the module's work items.
- `intake`: delete (needs `destructive` true and the owner's switch described in `config.md`).
