# Planning destinations
Brainstorms, designs and plans go in project Pages, never repository files. Work items own scope and acceptance. This overrides plugin defaults that write specs to the repository.

- Check existing Pages and tasks first with `page list` and `task search`, and match by identity, not title.
- `page create` takes `name` and a Markdown `body`. Pass `task` (an identifier such as `ABC-12` or a UUID) to attach the new Page to that task in the same call, instead of a separate `page link`. An unknown task creates nothing. If the result says `attached` is false, the Page exists but is not attached: use `page link` with its id, and never create it again.
- Edit a Page only with `page patch`, which replaces one `section` by its heading or adds an `append_section`. It keeps the rest of the Page.
- `page link` attaches a Page to a task, and `page attached` lists the Pages attached to a task.
