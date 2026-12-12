# Planning destinations
Brainstorms, designs and plans go in project Pages, never repository files. Work items own scope and acceptance. This overrides plugin defaults that write specs to the repository.

- Check existing Pages and tasks first with `page list` and `task search`, and match by identity, not title.
- `page create` takes `name` and a Markdown `body`.
- Edit a Page only with `page patch`, which replaces one `section` by its heading or adds an `append_section`. It keeps the rest of the Page.
- `page link` attaches a Page to a task, and `page attached` lists the Pages attached to a task.
